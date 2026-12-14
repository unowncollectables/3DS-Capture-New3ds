# 3DS Capture — Long Shift Report

**Shift:** Dec 11, 2026, ~14:03 → ~19:32 EST (Nate's order: "take 5 hours and 30 mins solid of designing that and testing implementing and improving it" + "make it like a 20 man crew").
**Project:** our own system-level 3DS screen streamer — a tiny Luma sysmodule on the SD card that streams both screens to a PC, capture-card style, not tied to any game.
**Governing doc:** DESIGN.md (updated in place this shift — §9 records every design change).
**Crew:** 20 lanes under one coordinator. Every lane's output is in the workspace under `~/workspace/3ds-capture/` (`lanes/`, `module-probe/`, `module-stream/`, `spike2-*/`, `test-package-*/`).

---

## 1. The proven list (PC-side, measured — evidence in the cited files)

**Design**
- **WCF2 protocol pinned** — `lanes/design-protocol/PROTOCOL.md` (normative) + `DECISIONS.md` (25 decisions). One baseline JPEG per frame per screen; 32-byte header with per-screen counters (gaps = drops) and payload CRC-32; six-rung adaptive ladder R0–R5 (sessions start R2; step-up needs 10 consecutive clean seconds — oscillation unreachable by construction); discovery state machine per DESIGN §4.2.
- **Sysmodule architecture pinned** — `lanes/design-arch/ARCHITECTURE.md` (4 threads + supervisor, log = RAM ring, inert-failure table, boot log format line-for-line) and `PROBE-PLAN.md` (the Phase 1 probe: ordered access attempts + O1–O9 decision tree).

**Build chain**
- **A Luma sysmodule .cxi builds end-to-end on this machine** — `lanes/buildchain/` (makerom v0.19.0 + ctrtool v1.3.0, official Project_CTR releases, vendored with hashes). Hello module verified structurally by two independent routes (ctrtool + our own `verify_cxi.py`).

**Encoder**
- **libjpeg-turbo 3.1.3** selected (= the exact version devkitPro portlibs ships for 3DS; IJG + modified BSD). Sizes at q70: 7,242 B (test pattern) / 13,958 B (photo-ish) per 400×240 frame — DESIGN §3.2's 15–40 KB band is conservative-to-right. Correctness PASS via an independent decoder (Pillow/system libjpeg). NEON trap checked at the binary level: portlibs' NEON objects are never dispatched on ARM11 (`simd_support = 0`); a WITH_SIMD=OFF build is still recommended for the module. Encoder heap peak 55,936 B; the sliced wrapper never grows its output buffer (overflow = drop frame) and returns errors as codes, never `exit()`.

**Modules (built + structurally verified; NOT run — Azahar cannot host sysmodules)**
- **Probe module** (`module-probe/probe.cxi`, 117,760 B, sha256 `f2b9ccc6…`): implements the full PROBE-PLAN sequence — service grants, framebuffer register read, address sanity, GX display transfer into its own buffer, liveness re-transfer, memory-pool measurement, soc grant timing — logging every attempt to `sdmc:/3ds-capture/capture.log` so a hang self-localises. Footprint 230,400 B vs the plan's 256 KiB cap.
- **Streaming module** (`module-stream/3dscapture.cxi`, 384,000 B, sha256 `2717ef31…`): everything real except capture (synthetic patterns behind `capture.h`) — config parsing, self-test log, four-thread structure, sliced JPEG, full WCF2 server with the pinned governor, UDP discovery responder. Total memory 1,380,896 B vs the 1,572,864 B ceiling (see §3, item D2).

**Safety (§0 — the hard constraint)**
- **Code audit signed CLEAN for every console-side tree** — `lanes/code-audit/AUDIT-1.md`, rounds 1–2: spikes, encoder wrapper, buildchain hello, probe module, streaming module. Exheaders verified from the built binaries: probe services exactly `srv:`/`gsp::Gpu`/`fs:USER`/`soc:U`, streaming module `srv:`/`fs:USER`/`soc:U`; **both FS access `0x8080` = Direct SDMC only**. No NAND path, no non-SDMC archive, no title/AM/FIRM operation anywhere.
- **Audit open item 4-A answered:** libctru's weak `__appInit` runs before `main()` in sysmodule builds and attempts APT/hid sessions — denied under our exheaders, no §0 consequence. Standing control point recorded in DESIGN §9.5: **no future exheader may grant APT or hid.**
- **Package safety verifier hardened** (`lanes/verifier/verify_package2.py`): adds a binary string scan (hard NAND terms = violations; soft terms = named warnings; declared exceptions printed, never silent) and sysmodule package shape checks. Selftest PASS; original (a)–(d) behaviour preserved exactly.

**Spikes / PC side**
- **Spike #2 full** (`spike2-full/`): both screens, console-side conversion to upright RGB, JPEG + WCF2, discovery responder. Viewer selftest PASS measured (packing + CRC vectors byte-exact; a corrupted payload drops with framing intact and the counter gap shows it). Fixed rung R2 send policy, drop-don't-buffer.
- **Simulator v2** (`lanes/simulator-v2/`): emits WCF2 through the *same* libjpeg-turbo 3.1.3 encoder as the console — byte-identical output on the reference frame. Selftest PASS via an independent reference parser (headers re-pack byte-for-byte; all payload CRCs OK; forced drop → gap + DROP_BEFORE; rung change + CONFIG_CHANGED).
- **Discovery, both ends**: console responder (`spike2-disc/source/probe.c`, host-proven field-by-field, malformed probes ignored) and viewer module (`lanes/discovery-viewer/discovery.py`, selftest 4/4: last-known 0.00 s, sweep 0.22 s, UDP probe 0.06 s, dry network returns None in 0.01 s). No broadcast anywhere.
- **Witness app v4.1 — Capture tab shipped** (`~/workspace/the-witness/`): WCF2 receiver with partial-read framing, vendored discovery, rung display, settings keys correctly registered. Pure-Python JPEG decoder measured honestly: 149 ms (pattern) / 393 ms (photo) per 400×240 q70 frame → ~2–3 fps display for real content, shed-and-counted. **Selftest 145/145 → 169/169 PASS**; UI smoke PASS under Xvfb.

**Verification**
- An independent verification lane re-ran/re-measured every headline claim (7 artifact hashes, both exheaders via its own ctrtool dumps, 8 selftests, 4 package gates, Witness 169/169, DESIGN.md integrity): **zero disagreements** (`lanes/verification/VERIFICATION.md`).

## 2. Packages staged (all verifier-gated, all DEV UNIT ONLY)

| Package | Contents | Gate | Card |
|---|---|---|---|
| **Test Package #2** — `test-package-2/test-package-2-sd.zip` (164,907 B, sha256 `94522be0…`) | Spike #2 full .3dsx (both screens, JPEG/WCF2, discovery) + PC viewer in `pc/` | verify_package2 dir + zip PASS, zero violations/warnings; v1 cross-check PASS | `test-package-2/TEST-CARD-02.md` |
| **Test Package #3** — `test-package-3/test-package-3-sd.zip` (54,167 B, sha256 `9c5ac684…`) | Probe module as `luma/sysmodules/3dscapture.cxi` (byte-identical to probe.cxi, hash-checked incl. inside the zip) + default `3ds-capture/config.txt`; `capture.log` on the removal list as a declared extra | verify_package2 dir + zip PASS incl. (e)/(f) checks; v1 cross-check PASS | `test-package-3/TEST-CARD-03.md` (12 steps; red XL excluded by name in bold; no-coexistence warning; §0.5 failure procedure) |

Built but **not packaged, deliberately**: the streaming module — it ships after the probe's verdict (DESIGN §9.2: same program ID/filename; the probe is the instrument, the streamer replaces it).

## 3. Design changes and discrepancies found (all recorded in DESIGN §9)

- **D1 — Memory under-count (the shift's most important correction):** both design memory tables omitted the `soc` context (**524,288 B**). The streaming module totals 1,380,896 B vs the 1,572,864 B ceiling — inside budget, ~192 KB headroom, not ~50%. Future buffers must be funded by named cuts.
- **D2 — 4:2:0 vs 4:4:4:** protocol pins 4:2:0; measurements show 4:4:4 nearly doubles edge fidelity (29.1 → 41.0 dB) for +35% bytes on screen content. Left as an explicit Phase 2 decision for Nate — not silently changed.
- **D3 — Protocol/Architecture conflicts** (thread count, config defaults, arena accounting): resolved case-by-case by the implementing lanes, each deviation written in PROBE-IMPL.md / STREAM-IMPL.md (e.g. ARCH defaults win → quality default 75 caps the ladder at R1; the module's discovery responder lacks PROTOCOL §6.1's 50 ms rate limit — audit-classified as no §0 relevance, network-flooding exposure only; `enc_ms_avg` telemetry reports 0).
- **D4 — Environment caveat:** this VM blocks unconnected UDP `sendto` (EPERM) — hit independently by three lanes. All UDP code carries a wire-identical connected-socket fallback that never runs on console/ordinary hosts; the simulator's discovery selftest validates bytes over a fake transport after trying the wire, and says so in its PASS line.

## 4. The unproven list (waits on Nate's dev unit — kept separate on purpose)

1. **Framebuffer access from a standalone sysmodule (DESIGN Unknown 5.1)** — the whole project's gating question. Test Package #3's probe run answers it; the O1–O9 tree is already written for every outcome.
2. Real ARM11 JPEG encode cost inside the budget (Unknown 5.2) — Spike #2's `spike2.log` gives the first numbers.
3. The real sysmodule memory pool vs the module's 1,380,896 B (Unknown 5.3, sharpened by D1).
4. soc behaviour/timing in a sysmodule at boot (Unknown 5.4).
5. Bottom-framebuffer rotation on real hardware; discovery on Nate's real LAN.
6. The `__appInit` ACL-denial behaviour on a real boot (established from exheaders + disassembly only).
7. Nothing in this project has run on any console yet. The red XL has received nothing and stays behind the §6.3 graduation gate.

## 5. Next hardware steps, in order

1. **Test Package #3 (probe)** on the Mario-edition dev unit → send back `sdmc:/3ds-capture/capture.log` (the whole short file; its VERDICT/SELFTEST lines name the outcome branch).
2. **Test Package #2 (Spike #2)** on the dev unit → send back `spike2.log` + a one-line verdict.
3. Phase 1 proceeds (real capture behind `capture.h` in the streaming module, then its package) or stops/redesigns per the probe's outcome branch — within §0 either way.

## 6. Drive manifest (Nate's standing rule: copies of everything in the Ghosts folder)

Drive folder: **Ghosts → "3DS Capture"** (folder ID `1A7v1aDkynpp_TI404n4IBcLOJSlZR1rq`).
**Batch 1** (uploaded + size-verified during the shift, 26 items): DESIGN.md (pre-§9 version), PROTOCOL.md, DECISIONS.md, ARCHITECTURE.md, PROBE-PLAN.md, BUILDCHAIN.md, hello.cxi, encoder RESULTS.md + encoder.zip, spike2-bottom/disc/full artifacts + notes, discovery.py + README, verify_package2.py + HARDENING.md, RECON.md, AUDIT-1.md (round 1 state), console_simulator.py, verify_package.py, Test Package #1 zip + card. Full table: `lanes/drive/MANIFEST.md`.
**Batch 2** (uploaded at close-out; manifest extended in the same file): updated DESIGN.md (with §9), this SHIFT-REPORT.md, simulator-v2 bundle, module-probe bundle, module-stream bundle, PROBE-IMPL.md, STREAM-IMPL.md, SIM2.md, TAB.md + wcapture.py + wdiscovery.py, AUDIT-1.md (final, rounds 1–2), VERIFICATION.md, Test Package #2 (zip + card), Test Package #3 (zip + card), SHIFT-LOG.md.

## 7. Lane roster (20)

Wave 1: design-protocol · design-arch · buildchain · encoder-hosttest · spike2-bottom · spike2-disc · discovery-viewer · verifier-hardening · witness-recon.
Wave 2: sysmodule-probe · sysmodule-stream · spike2-full · simulator-v2 · witness-capture-tab · code-audit (round 1).
Wave 3: packaging-spike2 · packaging-probe · code-audit round 2 · drive copies · verification.
Coordination + integration (DESIGN §9, this report, dashboard entry): the coordinator.

---

# ADDENDUM — Shift 2 + Recovery Leg (appended Dec 11, 2026, 19:30 EST)

**What happened:** Shift 2 (the resumed crew, ~55 lanes, 14:46→~17:58 EST) landed its waves but ended without delivering its consolidated report — its record lived in BACKLOG.md, DESIGN.md §9.8/§10, and 52 lane folders. A recovery captain leg (17:59→19:30 EST) recovered the record, independently verified the headline claims, worked the remaining backlog to the clock, and delivers this addendum as the day's final consolidated section. Full Shift-2 ledger: `BACKLOG.md`. Recovery-leg records: `lanes/s2-verification5/VERIFICATION-6.md`, `lanes/s2-finalcheck/FINAL-CHECK.md`, `lanes/s2-triage/DRY-RUN.md`, `lanes/s2-card04/CARD04-AUDIT.md`.

## A. What Shift 2 actually did (verified against its brief — waves A–E + rolling backlog + matrix)

- **Wave A — Witness decoder FIXED, not documented.** The v4.1 Capture tab's pure-Python JPEG decoder (~150–390 ms/frame, 2–3 fps) is replaced by a Pillow fast path measured 100–800× faster (PC-resident decode 2.24 ms median / 6.59 ms p95, latency harness ruler validated to ≤0.2 ms), pure-Python kept as automatic fallback. Witness is now **v4.2.2, selftest 206/206** (re-run by the recovery leg's verification lane: 206 PASS / 0 FAIL). Autoconnect (boot-to-picture: 2 steps), session identity gating, multi-console target pin, DS-mode "went dark" state, and a live "PC delay ~N ms" readout all shipped (v4.2/v4.2.1/v4.2.2).
- **Wave B — Streaming module completed** behind its `capture.h` interface: both screens, governor extracted and **real bugs fixed** (cpu_frac was half the true value; metric windows mislabelled; enc_ms_avg was reporting 0), config parser rebuilt after a 72-case hostile-input suite found 8 defects (incl. a truncation bug silently rewriting fps_cap 20→2), discovery v2 alignment across every implementation, framebuffer converters written and pixel-proven for both the BGR8 and RGB565 GX paths. Module: 388,096 B, sha256 `614e4def…`, memory 1,401,144 / 1,572,864 B. **§0 audits round 2 (AUDIT-2) and round 3 (AUDIT-3): CLEAN-WITH-NOTES, signed** — exheaders re-verified from the binaries (services exact, FS `0x8080` Direct SDMC only).
- **Wave C — Breaking it first.** 260,000+ fuzz cases across the WCF2 parser and discovery responder (every finding got a fix lane + re-test: wcapture F-1/F-2/F-3, responder rate-limit + bounded drain, parser CRC-on-empty); **two 65-minute soaks** — the first exposed a simulator frame-builder bug (oversize frames desyncing the encoder helper; root-caused by FIX-SIM after the soak lane's own mechanism was disproven), the second ran **clean**: 98,011 frames received, reconciliation exact on both screens, 0 corrupt, 0 aborts.
- **Wave D — Phase 2 evidence.** 4:4:4 evidence card: 4:4:4 at q70 beats 4:2:0 at q85 on edges on **every** scene (edge-PSNR 26.79 vs 22.27 dB avg) for +25% bytes; the switch is implemented behind a flag (default unchanged) — **adoption is Nate's decision**. DSP-audio feasibility: FEASIBLE-WITH-CONDITIONS; the access question is built into **Test Package #4** (probe + one delimited read-only DSP step, no new grants, AUDIT-3 signed) — **Package #4 supersedes #3** (same program ID/filename; #3 untouched and still valid). Ladder model (sobering, kept): R0 (30 fps q80) needs ARM11 encode factor ≤3.1; at factor ≥5 the honest Phase 1 expectation is R4–R5-class — §10's R0 target is labelled ASPIRATIONAL pending Spike #2 calibration. NEXT-PHASE.md consolidates the post-probe readiness checklist (39 items).
- **Competitive matrix — DESIGN.md §10** (13 live sources): nine axes scored for NTR 3.6, NTR-HR, HzMod, wired boards. §10.4's honest scoreboard stands: wired wins latency, raw fidelity, zero game cost, and DS-mode coverage **permanently**; our positioned wins are setup friction, discovery (no wireless rival has any), both-screens-at-budget, wireless cost-to-the-game, and system-level coverage. NTR-HR leads raw wireless frame rate and audio today — both gaps named with tasks.
- **Verification culture held:** four independent verification batches in Shift 2 (V1 10/10, V2 8/8, V3 4/4, V4 4/4 AGREE, zero disagreements), plus R7's re-verification of Shift-1 claims (encoder heap peak 55,936 B reproduced exactly; governor anti-oscillation proof re-run; simulator byte-identity extended to 120 frames).

## B. What the recovery leg added (17:59→19:30 EST)

1. **Record recovery + independent verification** (VERIFICATION-6): package gates re-run — **#2/#3/#4 PASS as dir and zip, 6/6, zero violations/warnings**; Package #4's CXI extracted and hash-confirmed (`e5fb817e…`, program ID `00040130000caa01`, placement/removal byte-identical to #3's); Witness selftest re-run 206/206; both module CXI hashes re-confirmed live. One literal disagreement found and fixed: BACKLOG carried 4 stale unchecked boxes (annotated/ticked with reasons — bookkeeping only).
2. **E1 Drive upload completed:** 144/144 items, 10,643,969 B, byte-size verified against the post-upload listing (folder now 188 files); manifest Batch 3 written. **Round-trip proof** (FINAL-CHECK): DESIGN.md, the streaming CXI, and Package #4's zip were downloaded back from Drive and hash-match local exactly (3/3). No substantive drift after the upload.
3. **Probe-log triage dry run:** the hardware-cards log parser **could not read the probe's dialect at all** (every probe line "unparsed") — fixed additively; 13 synthetic logs covering O1–O9 + all four DSP branches now triage to the correct branch + next action, **13/13, parser selftest 27/27** (17 original + 10 new). The one-page triage table is DRY-RUN.md §6. Documented limit: a hang before SD bring-up produces no log at all — the table carries the "no log = O8-class" rule.
4. **Test Card #4 cold-read audit:** all 5 checks PASS (2 wording gaps fixed in the card only — it now states #4 is the current run and cites §0.5; the zip is unaffected and re-verified PASS).
5. **Dashboard:** dev-log entry #98 (Shift 2) + project-10 next step updated.

## C. Packages staged (final state, all verifier-gated, DEV UNIT ONLY)

| Package | State |
|---|---|
| **Test Package #4** — `test-package-4/test-package-4-sd.zip` (sha256 `305a0d36…`) | **THE current probe run.** Audio-probe variant (probe + read-only DSP step), replaces #3 on the card. Card audited cold; gates PASS dir+zip (recovery leg). |
| **Test Package #3** — `test-package-3/test-package-3-sd.zip` (sha256 `9c5ac684…`) | Superseded by #4 — do not run instead. Untouched, still valid. |
| **Test Package #2** — `test-package-2/test-package-2-sd.zip` (sha256 `3b4acc7e…`, re-staged in Shift 2 with enc_ticks logging) | Spike #2: both screens, JPEG/WCF2, discovery. Run after the probe. |
| Streaming module CXI (`614e4def…`) | Built, audited, **still deliberately unpackaged** — ships after the probe verdict. |

## D. Drive manifest state

Ghosts → "3DS Capture" (folder ID `1A7v1aDkynpp_TI404n4IBcLOJSlZR1rq`): **196 files** — 44 (Shift 1) + 144 (Shift 2, Batch 3) + 8 (Batch 4, the final records: this report, final BACKLOG.md, final MANIFEST.md, DRY-RUN.md, CARD04-AUDIT.md, VERIFICATION-6.md, FINAL-CHECK.md, and the fixed parse_capture_log.py — exact list in MANIFEST.md Batch 4). Every batch byte-verified; three files additionally round-trip hash-verified. The stale `the-witness-app.zip` was **not** uploaded as current — see open items.

## E. The honest unproven list (unchanged in kind, sharpened in detail)

1. **Framebuffer access from a standalone sysmodule** — still the gating question; Package #4's run answers it (O1–O9 tree + triage table ready).
2. Real ARM11 encode cost / the ladder's true rung (G1 model: R0 needs factor ≤3.1) — Spike #2's log answers it.
3. Sysmodule pool vs the module's 1,401,144 B; soc-at-boot; bottom-screen rotation layout on hardware; discovery on Nate's real LAN; `__appInit` denial on a real boot; DSP shared-region readability (Package #4's second verdict).
4. **Nothing in this project has run on any console yet.** The red XL has received nothing and stays behind the §6.3 graduation gate.

## F. Open items that are Nate's calls (not silently carried)

- **WITNESS-REZIP — BLOCKED, needs his explicit go-ahead.** The shipped `the-witness-app.zip` is a stale Dec-9 v4.1-era archive (no Capture tab, no wheels); the re-zip lane was stopped by a runtime execution-risk flag on the Witness tree and was **not** retried by another route (evidence: `lanes/s2-witness-rezip/REZIP.md`).
- **4:4:4 chroma adoption** — evidence card ready (`lanes/s2-chroma/EVIDENCE-CARD.md`); switch built, default unchanged.
- **G-3 held remainder** (second-toolchain sensitivity build) — needs a coordinator decision on the shared /opt/devkitpro; **G-10** (formal Python version-range policy) — owner decision. Both documented, neither blocking hardware.

## G. Next hardware steps, in order

1. **Test Package #4** on the Mario-edition dev unit → send back `sdmc:/3ds-capture/capture.log` whole (its VERDICT + DSP VERDICT lines name both branches; triage table: DRY-RUN.md §6).
2. **Test Package #2** on the dev unit → `spike2.log` + one-line verdict (first real encode timings; calibrates the ladder).
3. Phase 1 capture integration proceeds or stops per the probe's branch — NEXT-PHASE.md is the checklist; §0 re-audit gates the integrated build either way.

---

# INTERIM NOTE — Shift 3 (appended Dec 11, 2026, ~22:30 EST) — MATERIAL FINDING

**Packages #3 and #4 as packaged can never execute — DO NOT RUN.** The Shift 3
research wave (lanes s3-rosalina, s3-ntr, s3-grants, s3-launch; Luma pinned at
78d2a27c, libctru at 0347d0da) established from source: Luma does not
scan-and-launch /luma/sysmodules/ — a CXI there only substitutes for a stock
sysmodule TID that PM launches via NS's stock dependency list, under an exact
<16-hex TID>.cxi filename. Our novel TID + friendly filename is inert. A #3/#4
run would return no capture.log, which the triage table would have misread as
an O8-class hang — the research wave caught this before it cost a hardware
session. In the same wave: the shipped probe was found flawed in three ways
(blocking gspInit GPU-right acquire; unsound QueryMemory(PA) gating; GX
transfer given PAs instead of VAs) — all designed out of the path-battery
probe now building (lanes/s3-probe2/). The capture mechanisms themselves
(bit-31 window, RSF static VRAM mapping, no-right display-capture info) are
grant-free on the evidence; the blocker is the launch vehicle, and the one
SD-only vehicle that exists (stock-TID substitution, Wumiibo-precedented) is
GREY against §0.2 item 3 and is therefore Nate's decision, not a lane's.
Full record: lanes/s3-launch/LAUNCH.md, lanes/s3-rosalina/ROSALINA.md,
lanes/s3-ntr/NTR.md, lanes/s3-grants/GRANTS.md.

---

# Shift 3 — Dec 11, 2026 (~22:2x–23:0x EST)

## The research wave — four verdicts

1. **Rosalina (lanes/s3-rosalina/ROSALINA.md; Luma pinned 78d2a27c):**
   Rosalina screenshots use no `gsp::Gpu`, no GX transfer, no service.
   Framebuffer addresses are read from GPU PDC registers through Luma's
   kernel-extension bit-31 physical-memory window, and pixels are
   converted in supervisor mode via Luma's custom SVC 0x80
   (`svcCustomBackdoor`), whose replacement SVC handler performs no
   per-process permission check for the custom SVCs. The load-bearing
   extra is Luma's kernel11 extension itself, not Rosalina's exheader.
2. **NTR (lanes/s3-ntr/NTR.md):** the "PA→VA mapping" is that same
   static bit-31 window (`VA = PA | 1<<31`, installed by Luma's
   k11_extension in every process) — no SVC, no grant, no exheader
   entry. NTR 3.6.1's capture change was to memcpy pixels through that
   window (in the stock `nwm` sysmodule process) instead of
   inter-process DMA. (Premise correction: NTR 3.6's source was
   released; the mechanism is source-proven.)
3. **Grants (lanes/s3-grants/GRANTS.md):** the capture mechanisms are
   grant-free on the evidence — bit-31 window dereference, the RSF
   static VRAM mapping (`1f000000-1f5fffff:r`, kernel-enforced
   read-only), and `ImportDisplayCaptureInfo` without the GPU right.
   The GPU right itself is a single-owner **blocking** lock and is the
   one path the design does not need.
4. **Launch (lanes/s3-launch/LAUNCH.md):** a novel-TID CXI in
   `/luma/sysmodules/` can **never** launch under stock Luma — there is
   no scan-and-load; PM launches sysmodules only via NS's stock NAND
   dependency list, and an SD CXI only *substitutes* for a stock TID
   under an exact `<16-hex TID>.cxi` filename. **Packages #3 and #4 as
   packaged are DO-NOT-RUN** (see the interim note above). Trap found:
   direct `pm:app` LaunchTitle of a `00040130` TID ending in `01`
   panics PM — the novel TID is renamed `00040130000caa01` →
   `00040130000caa02` for any future novel-TID build (DESIGN.md §9.9).

## Probe flaws found (in the shipped probe, all designed out of probe2)

- **Blocking `gspInit` GPU-right acquire** — the probe could hang inside
  `gspInit` before any logging, or hold the single-owner right for
  ~15 s and stall HOME/the first title; its later Step-2 acquire log
  line was evidence of nothing (libctru caches the right).
- **Unsound `QueryMemory(PA)` gating** of the framebuffer-read path.
- **GX transfer given physical addresses instead of virtual
  addresses** — GSP translates GX parameters as VAs; PAs manufacture a
  false negative.

The replacement is the probe2 path battery (lanes/s3-probe2/): every
candidate path (bit-31 registers/pixels, static window, no-right
gsp-info, GX with VAs + non-blocking TryAcquireRight, app-only
backdoor) tested in one session, V0–V9. **AUDIT-4
(lanes/s3-audit3/AUDIT-4.md) signed all three artifacts
CLEAN-WITH-NOTES** (baseline CXI N1/N2, mapping CXI N1/N2, .3dsx
N1/N2/N3 — standing libctru/launcher-grant properties, no findings).

## The current hardware ask — Test Package #5

**Test Package #5 supersedes Package #4 as the current ask.** App
vehicle only: the audited probe2 `.3dsx` under the Homebrew Launcher,
dev unit (Mario-edition) only, one run, send back
`sdmc:/3ds-capture/app-probe.log` whole. No CXI is in the package.
Zip: `test-package-5/test-package-5-sd.zip`, 54,133 B, SHA-256
`97907bdf1dd4fbce9d991d883f3200dbde36846056adb3c32f06adb76a493220`
(verifier PASS on both the folder and the zip; independently
re-verified at this close-out — see lanes/s3-closeout/CLOSEOUT.md).
Record: test-package-5/PACKAGE-5.md; card: TEST-CARD-05.md.

## QEMU ladder verdict (lanes/s3-qemu/QEMU-MEASURE.md)

Encoder cost is now **measured** (guest instruction counts under QEMU,
ARM1176 model, byte-identical JPEG output 8/8 cells; cycles derived
via a stated CPI bracket 1.00/1.35/1.75 — emulation-measured,
encode-only, not hardware). At 804 MHz, CPI-central: top-screen q70
4:2:0 encode ≈ 20 ms/frame; **R5 (10 fps top-only) is SUSTAINABLE,
R2–R4 MARGINAL, R0/R1 IMPOSSIBLE**; 4:4:4 costs ×1.58 and is dead as a
streaming default; **at 268 MHz no rung is sustainable** — the
New-3DS-only posture is arithmetic. DESIGN §10's R0 target (30/10
@q80) is re-labelled **aspirational** (DESIGN.md §9.9d).

## The decision pending — Nate's A/B vehicle call

Decision memo: lanes/s3-fallback/DECISION-MEMO.md (§9 is the verbatim
decision text). The CXI launch vehicle is **undecided and is Nate's
call, not a lane's**:

- **Option A — stock-TID substitution (target `nfc`,
  `0004013000004002.cxi`):** boot-automatic, pure SD, Wumiibo-precedented;
  amiibo is dead while installed; GREY against §0.2 item 3 (occupies a
  stock role). The memo's recommendation.
- **Option B — one tap per boot:** a launcher triggers direct
  `pm:app` LaunchTitle of our (renamed) novel TID; nothing replaced,
  no rules bent; fails the design's autostart property.

Nothing is built toward either option without Nate's word.

## Honest unproven list — as it now stands

- **Every capture mechanism is unproven ON HARDWARE** until Test
  Package #5 runs on the dev unit. All Shift 3 mechanism findings are
  source/emulation evidence, not a console run.
- **The CXI vehicle is undecided** (A/B above); no CXI ships in
  Package #5 and none will be packaged until Nate decides.
- **The encoder numbers are emulation-measured and encode-only**
  (instruction counts + a modelled CPI bracket; conversion/capture
  cost excluded). Spike #2's hardware log remains the calibration
  that settles them.
- Packages #3/#4 remain DO-NOT-RUN and untouched; the Witness re-zip
  remains blocked pending Nate's explicit go-ahead (stale
  the-witness-app.zip was not uploaded in this shift's Drive batch).

---

## Shift 4 addendum — 2026-12-11 (late): Nate decided Option B; vehicle built, audited, packaged

**The decision (DESIGN.md §11, written the night it was made):** Nate chose
**Option B — one tap per boot, nothing replaced** — declining Option A's
NFC-shadowing despite the crew's recommendation. The §0 no-replacement rule
stands **exactly as written, unamended**; "starts by itself at power-on" is
permanently off the promise list. Everything else stays: one launcher tap,
then whole-session capture (HOME, every title, both screens).

**Mechanism (source-proven, lanes/s4-b-mechanism/MECHANISM.md):** a
zero-install .3dsx launcher issues `pm:app` LaunchTitle for our own novel
TID `00040130000caa02`; the loader serves `/luma/sysmodules/00040130000CAA02.cxi`
from SD (CXI branch precedes any NAND fallback; media type never consulted).
Directly launched processes are never AUTOLOADED, so PM's dependency
cleanup can never kill it — it survives launcher exit, HOME, and title
switches, ending only on TerminateTitle, reboot, or its own exit. Four
alternative shapes rejected with §0 reasons (dependency/CIA launcher,
applet, NTR-style injection, 3GX trigger). Two corrections to the prior
record: **PATCHGAMES is not required** for the CXI path (only "Enable
loading external FIRMs and modules"), and `isTitleLaunchPrevented` is a
hardcoded ErrDisp check, not a config list.

**Built:** module rebuilt under `…caa02` (RSF Version 2; makerom's TID low
byte follows it) plus the missing PM termination-notification (0x100)
shutdown thread MOD2 — final CXI 388,096 B, sha256 `b3255011…`. Launcher
.3dsx built (185,256 B, sha256 `f238731a…`): A start / X stop / START exit,
own SD log, honest labelled-inference status (the module has no heartbeat;
named in LAUNCHER.md, not faked).

**Audit:** AUDIT-5 signed **CLEAN-WITH-NOTES** from the binaries — module
services exactly {srv:, fs:USER, soc:U}, FS 0x8080 SD-only, no APT/hid
grants, and the only `00040130` identity in either binary is our own caa02.

**Package #6 staged** (test-package-6/, zip sha256 `a229c633…`): the
vehicle test — launch, residency, streaming (synthetic pattern; real
capture remains Package #5's open question). **Package #5 is unchanged and
remains the immediate ask; #3/#4 stay DO-NOT-RUN.** Dev unit only.

**Verifier resolution:** both package verifiers failed #6 solely on their
pre-§11.4 title-ID regex hitting the mandated filename. Both were amended
with a narrow §11.4 exception (own TID only, single module file, exact
`luma/sysmodules/` path only): Package #6 now PASSES both (dir + zip),
#2/#5 still PASS, and planted fixtures — nfc-TID rename, extra TID file,
second module — all still FAIL (lanes/s4-verifier/RESULTS.md).

**Rolling work:** half-res ladder amendment PROPOSAL (R5'/R6'/R7'; three
open questions for Nate, not adopted) and calibrate.py proven end-to-end on
a synthetic Spike #2 log — the real log is now a drop-in.

**Drive:** Batches 7–9 (Ghosts → "3DS Capture"): Package #6 + card +
AUDIT-5 + DESIGN/STREAM-IMPL/LAUNCHER, MECHANISM + polish deliverables,
amended verifiers — all byte-verified; manifest current. **Dashboard:**
dev-log entry #100 + project-10 next step updated.

**Unproven (unchanged in kind):** nothing in the B chain has run on a
console. Package #5's log decides real capture; Package #6's run decides
the vehicle. Red XL has received nothing.

---

# Shift 5 addendum — 2026-12-12 (closeout lane S5-CLOSE)

**Headline:** the one-session hardware run is staged end-to-end
(SESSION-CARD: Packages #5 → #6 → #2 in one sitting on the dev unit);
both ladder variants are built behind a switch with the default
pinned; five viewer defects were found and fixed, plus a sixth in the
session layer; and every Shift 5 claim was independently re-verified
with **zero disagreements**. Nothing ran on a console this shift.

## The proven list (PC-side, measured — evidence in the cited lane records)

- **Session card staged** — `session-plan/SESSION-CARD.md` (+ its
  SESSION-PLAN) runs Packages #5 → #6 → #2 in one sitting, branch
  table over all four logs (lanes/s5-session/SESSION.md). Closeout
  appended a plain-words recovery-behaviour appendix and the triage
  pointer; the card's steps are unchanged.
- **Both ladder variants behind the switch** — module host suites
  **213/213 PASS** (23 pinned governor + 93 variants + 97
  wire/half-res, ASan-clean where applicable); `ladder_variant`
  config switch, **default pinned**; tree CXI is now the ladder build
  `e8e586b0…`, a tree artifact only (lanes/s5-ladder-module/).
  PC side: simulator-v2 + standalone viewer handle half-res streams
  with honest labelling (lanes/s5-ladder-sim-viewer/).
- **Five viewer defects found + fixed:** half-res streams desynced
  the Witness viewer (fixed) and needed the standalone viewer's
  half-res support completed; forged STREAM_END accepted by the
  Witness (F-W1) and by the standalone viewer (F-P1) — both now
  CRC-checked and rejected; Witness reconnect never resumed frames
  (F-W2, fixed — reconnect restores the stream with drop counters
  clean); standalone-viewer frame loss was invisible in its
  accounting (F-P2, fixed). All three `pc_viewer.py` copies are
  byte-identical `db261043…` and PASS selftest; Witness selftest
  **211/211 PASS** (lanes/s5-viewer-chain/, lanes/s5-fix-pviewer/).
- **Session-layer phantom-STREAMING watchdog fix** — a frozen console
  with an open socket left the session claiming STREAMING forever;
  an opt-in frame-silence watchdog (default off) now ends it in
  bounded EXHAUSTED, with permanent regressions S1b/R1 + R2
  (lanes/s5-disc-inject/, suite **11/11 PASS**).
- **Config fuzz round 3 clean** — **120,000** grammar-generated
  cases, 0 oracle mismatches, 0 sanitizer reports; log-write
  injection 27/27; launcher pieces 17/17; the Shift-2 hostile suite
  reproduces exactly its known reclassified baseline, no new
  failures (lanes/s5-fuzz/).
- **Disc-inject 11/11** — kill / freeze / impostor / identity /
  restart scenarios all behave to spec after the watchdog fix
  (lanes/s5-disc-inject/).
- **Triage runner 40/40** — combined `session_triage.py` verdicts
  all four session logs in one sheet; selftest 40/40 PASS
  (lanes/s5-triage/).
- **README acid test PASS** — a clean-room rebuild from BUILDING.md
  alone produced a byte-identical audited CXI `b3255011…`
  (lanes/s5-readme/).
- **Soak completed, segmented** — **7,200 s** cumulative streamed
  time (4 × 1,800 s frozen-reconciled segments), **182,374 frames,
  0 CRC failures, 0 decode failures**, in-flight 0 at every drain
  (lanes/s5-soak2/SOAK5B.md).
- **Verification: zero disagreements** — S5-VERIFY independently
  re-ran every lane's counts (213 host checks, Witness 211/211,
  pc_viewer ×3, disc-inject 11/11, triage 40/40, package verifiers
  12/12 PASS) and agreed with every lane
  (lanes/s5-verify/VERIFICATION-5.md).
- **Packages #2/#5/#6 unchanged and still gated** — both verifiers
  PASS on dir + zip for all three (12/12); Package #6's audited CXI
  is still `b3255011…` on disk.

## The build/ artifact-loss incident (stated plainly)

The ladder lane's `build.sh clean` (`rm -fr build/`) deleted the
previously preserved superseded artifact pairs under
`module-stream/build/superseded-*`. The audited CXI was never at
risk (identical copies in Package #6 and the cleanroom tree). Two
CXIs were recovered — the audited `b3255011…` and the caa01
`614e4def…` — and now live permanently in
`module-stream/superseded/` (outside `build/`). **Not recovered:**
the caa02-noshutdown CXI `b19290ef…` and both superseded ELFs; their
hashes remain recorded in STREAM-IMPL.md. They are reproducible in
principle from the known source state; they were not rebuilt.
BUILDING.md §4/§9.5 now warn that restaging Package #6 from the live
tree would copy the ladder CXI, not the audited one.

## The unproven list (kept separate — waits on hardware / Nate)

- **Nothing in Shift 5 ran on a console.** The one-session hardware
  run (SESSION-CARD, dev unit only, red XL excluded) is the next
  step; the four returned logs are what the triage runner eats.
- **Q1 half-res adoption is Nate's call** — both variants built,
  default pinned; the ladder tree CXI is unaudited and unpackaged.
- **4:4:4 adoption is Nate's call** (carried from Shift 2).
- **F-LOG-1** (module log short-write accounting) is unfixed by
  design — a design call is pending; repro in lanes/s5-fuzz/.
- **Flaky simulator-v2 half-res selftest** first-frame
  CONFIG_CHANGED race: failed once, passed on re-run (soak2
  pre-flight note). On file; not pinned down.
- **E1** (external SIGTERM reaper) is an environment finding, not a
  product defect; the segmented soak is the working workaround.
- **WITNESS-REZIP remains BLOCKED** — needs Nate's explicit
  go-ahead; untouched this shift.
- §0 unchanged; Option B stands (one tap per boot, nothing
  replaced) — not re-proposed.


---

# Shift 6 addendum — 2026-12-13 (closeout lane S6-CLOSEOUT)

**Headline:** F-LOG-1 is closed, the simulator race that flaked the
half-res selftest since Shift 5 is pinned and fixed, clean-room #2
caught a wrong-CXI restage that both verifiers passed (and the
verifiers now catch it themselves), and the session card survived a
literal rehearsal. The latency model and the audio design are both
written to buildable depth. Every Shift 6 headline claim was
independently re-verified: **S6-VERIFY 6/6 AGREE, no disagreements.**
Nothing ran on a console this shift; §0 unchanged, Option B stands,
WITNESS-REZIP untouched.

## Per-lane summaries

- **S6-CLEANROOM (lanes/s6-cleanroom/CLEANROOM.md) — the shift's
  headline incident, plainly:** following BUILDING.md's numbered
  steps exactly as written staged the WRONG CXI into a Package #6
  restage — the Shift 5 ladder build `e8e586b0…` instead of the
  audited `b3255011…` — because §9.5 step 1 named the live tree path
  as the audited binary and the correction lived only in a trailing
  addendum. Both package verifiers PASSed the wrong-CXI package.
  BUILDING.md was fixed (two-CXI warning, hash gate in the steps,
  manifest contents enumerated) and Attempt 2 PASSed with the
  audited CXI. The shipped Package #6 was never touched.
- **S6-LATENCY (lanes/s6-latency/LATENCY-MODEL.md):** the first
  end-to-end latency budget with every term sourced and classified.
  Partial totals (sourced terms only): R5 full-res ≈82.2 ms
  mean-sampling / ≈32.2 ms pure pipeline; R5′ half-res ≈40.9 ms /
  ≈15.9 ms. Encode dominates the console side; the missing terms are
  named, not zeroed (see Unproven).
- **S6-ADOPT (lanes/s6-adopt/):** Q1 half-res and Q2 4:4:4 are now
  each one word from Nate — evidence, full adoption diffs and
  rollback per question, paperwork only, defaults untouched.
- **S6-REHEARSAL (lanes/s6-rehearsal/):** the SESSION-CARD's PC-side
  steps were executed literally, timed, against a fake SD and a host
  emitter; the divergences found (starting with: the three zips were
  not in one place and the card never said where; the Stage 2 viewer
  was never named) were fixed in the card's wording. The amended card
  is the one Nate will run from.
- **S6-AUDIO (lanes/s6-audio/AUDIO-DESIGN.md + audio_proto.py):**
  audio is designed to buildable depth — IMA-ADPCM over a proposed
  WCF audio packet revision, a viewer sync/drift design, and
  per-rung budgets — with a PC prototype that passes its selftest
  (1,640 B wire packet → 33,546 B/s; +300 ppm drift estimated
  exactly; 251 real simulator frames paired). Design only: no
  console code, no protocol adopted.
- **S6-LOG (lanes/s6-log/):** F-LOG-1 closed. The log layer now
  counts lost records and bytes on every loss path (peek-then-commit
  flush, `LOGLOSS` surfacing, STATS counters), design in
  DESIGN-LOG-ACCOUNTING.md, host fault-injection proven.
- **S6-RACE (lanes/s6-race/S6-RACE.md):** the Shift 5 flake is
  pinned: two related races on per-frame configuration in the
  simulator sent the first frame of a new configuration without
  CONFIG_CHANGED — 54/300 pre-fix runs failed (18%). Fixed in the
  simulator; the selftest was not touched.
- **S6-VERIFIER-ID (lanes/s6-verifier-id/VERIFIER-ID.md):** the
  cleanroom incident's systemic fix — payload-identity check (g) in
  both verifiers; the wrong-CXI fixture now FAILs. Shipped packages
  unmodified.
- **S6-COMSEG (lanes/s6-comseg/):** a JPEG COM-segment timestamp
  amendment (capture / encode-done / enqueue / send-start ticks) as
  a PROPOSAL, prototype 17/17 PASS — not adopted; it is the
  instrument that would price the latency model's AWAITS-HARDWARE
  send-queue term absolutely.
- **S6-DOCFIX (lanes/s6-docfix/DOC-FIX.md):** DESIGN.md factual
  corrections only, incl. the 4:4:4 byte cost (§9.4: +25% q70 /
  +26% q85 six-scene mean; +35% is the spike scene alone).
- **S6-CARDSTRINGS (lanes/s6-cardstrings/REPORT.md):** card/log
  string sweep; TEST-CARD-06 step 11 now matches the launcher's
  actual on-screen string verbatim. Packages untouched.
- **S6-SVCCHECK (lanes/s6-svccheck/SVCCHECK.md):** the audio B2
  check, read-only: `svcQueryMemory` present,
  `svcInvalidateProcessDataCache` absent in the audited streaming
  CXI — B2 becomes a C2-class exheader decision for Nate.
- **S6-VERIFY (lanes/s6-verify/VERIFY.md):** independent
  verification — **6/6 AGREE, no disagreements** (cleanroom,
  verifier-ID, F-LOG-1, race fix spot-check, rehearsal, docfix).
- **S6-COMSEG-ADOPT (lanes/s6-comseg-adopt/):** the COMSEG
  adoption packet — C1 (4-tick / 3-tick / no) and C2 (EXT_TICKS flag
  bit / no bit) written out in full; paperwork only.
- **S6-WITNESS-HALFRES (lanes/s6-witness-halfres/):** blocker B6
  closed as already-fixed-in-tree: the Witness tab's half-res
  handling had landed in Shift 5 (F-HALF) after the stale citation
  B6 was written from; the lane verified current behaviour with
  repro scripts. The shipped Witness ZIP was not rebuilt.
- **S6-CONNERR (lanes/s6-connerr/S6-CONNERR.md):** the run-72
  ConnectionError one-off — a real defect in the same seam was
  proven and fixed in the selftest (its probe connection was itself
  a viewer session); the simulator is spec-correct and untouched.
  Run 72's own event is honestly not pinned to that mechanism.
- **S6-PROBE2-BACKPORT (lanes/s6-probe2-backport/):** the F-LOG-1
  fix backported to probe2 on a copy — patch ready and host-proven,
  re-audit plan priced, frozen instrument untouched:
  do-not-rebuild-before-session, trigger-based.
- **S6-CLOSEOUT (lanes/s6-closeout/CLOSE.md):** this addendum,
  the BACKLOG Shift 6 section, Drive Batch 11 (byte-verified), and
  the dashboard payloads for the parent.

## The proven list (PC-side, measured — evidence in the cited lane records)

- F-LOG-1 closed with host fault-injection proof (S6-LOG).
- Simulator CONFIG_CHANGED race reproduced 54/300 pre-fix and fixed
  in the simulator (S6-RACE); the connerr selftest defect likewise
  reproduced deterministically and fixed (S6-CONNERR).
- Clean-room #2: Attempt 2 restages Package #6 with the audited CXI
  `b3255011…` under the fixed, hash-gated BUILDING.md (S6-CLEANROOM).
- Both verifiers now reject a wrong-CXI package (check (g);
  S6-VERIFIER-ID fixture matrix).
- Audio prototype selftest PASS and COMSEG prototype 17/17 PASS
  (both PC-side only).
- Verification: S6-VERIFY 6/6 AGREE, no disagreements.
- Packages #2/#5/#6 unchanged (closeout hash check in
  lanes/s6-closeout/CLOSE.md).

## The unproven list (kept separate — waits on hardware / Nate)

- **Nothing in Shift 6 ran on a console.** The one-session hardware
  run (SESSION-CARD: Packages #5 → #6 → #2, dev unit only, red XL
  excluded) remains the next step.
- **Latency totals are partial sums, not glass-to-glass:**
  framebuffer access, console send-queue dwell, network propagation
  and panel terms are AWAITS-HARDWARE and excluded, not zero.
- **Audio is a design, not a feature:** B1 protocol adoption, B3
  qualifying-yes definition and B4 codec ears call are Nate's; B2
  needs his C2-class exheader decision (the SVC is absent).
- **Adoptions pending Nate:** Q1 half-res (packet ready; gated on
  Spike #2 calibration per its own proposal), Q2 4:4:4 (packet
  ready), COMSEG C1/C2 (packet ready).
- **Probe2 backport is patch-ready only** — deliberately not built
  into the frozen instrument before the session.
- **WITNESS-REZIP remains BLOCKED** — needs Nate's explicit
  go-ahead; untouched this shift.

---

# SHIFT 7 ADDENDUM (Dec 13, 2026, 18:22–20:35 EST) — the testing runway

Ordered 18:21→21:00 EST; Nate starts testing at 21:00. Actual finish 20:35 EST — all scope landed and independently verified ahead of his start; the remaining minutes to 21:00 were not padded. Live queue: SHIFT7-QUEUE.md.

**Package sweep (Lane A):** Packages #5/#6/#2 all READY — zip ≡ sd/ byte-for-byte; #5 probe2.3dsx af409f88…, #6 CXI b3255011… + launcher f238731a…, #2 dd9df11b… + viewers db261043…; both verifiers × 3 packages × dir+zip = 12/12 PASS; payload-identity check (g) fires on the wrong-CXI fixture (4/4). Cards 05/06/02 + SESSION-CARD line-check clean. Two record-level staleness items in PACKAGE-6.md fixed by dated addendum; no package content changed.

**Branch pre-builds (Lane B):** full map (B1, B1b, B2, B3a/b, B4a/b/c, B5, B6, B7, DSP D1–D5) keyed to exact log lines. Pre-built: bit31-window CXI (16765c51…) and static-window CXI (10d75908…), §0 source-checked only — pre-built ≠ audited; gsp-info/gx-transfer scaffolds compile-clean, CXIs gated on Nate's gsp::Gpu grant decision (brief-only by design); six single-line probe_paths config variants; DSP B2-CHECK (streamer exheader lacks cache SVCs 84/85 → grant packet bundled). Cold-executable briefs for every other branch. Vehicle flag: probe2's CXIs carry retired TID …caa01 — re-TID build required before any CXI-vehicle confirmation.

**Triage standby (Lane C):** session_triage selftest 42/42 (dialects checked against the binaries inside the staged zips; two verdict-neutral drifts fixed additively — module discovery-probe line, spike DROP no-encoder line). Table coverage complete + 6 supplement rows. 22 reply drafts written, record-only, unsent (lanes/s7-triage/REPLY-DRAFTS.md).

**Decision packets (Lane D):** all six located and refreshed — B2 one-word form appended (grant55/no); audio blockers corrected; COMSEG current (4tick/nobit); Q1 citation corrected, Spike #2 gate still unmet; Q2 numbers verified (+25%/+26%, ×1.54); WITNESS-REZIP still BLOCKED, untouched, zip byte-identical.

**Verification (Lane E):** A/B/C AGREE on re-derived evidence. D DISAGREE (partial) on two stale sub-claims → Lane G corrections. No lane missing.

**The mangling incident (Lanes G+I):** at 18:23:38 EST an unexplained single write event mangled module-stream/3dscapture.cxi and module-stream/superseded/pre-s5-ladder-b3255011.cxi (NCCH headers stripped, 0x600–0x800 duplicated at 0x800–0xA00; neither parseable afterward). Cause UNEXPLAINED — no record, log, or script accounts for it; not attributed to any lane. Forensic snapshots preserved (lanes/s7-forensics/). Lane I's scratch rebuild reproduced the lost live-tree build bf1b2607… byte-identically from source; the coordinator healed both files in place and hash-verified them (tree CXI bf1b2607…; superseded copy genuine b3255011…). Tonight's packages were never affected — Package #6 re-verified b3255011… in zip and sd/ by three separate lanes.

**Refill (Lanes F+H):** Drive Batch 12 (12 items, byte-size + md5 verified; folder 339 files; manifest updated). Dashboard dev-log entry #103 + project-10 next step updated (invoked by the coordinator after Lane F hit the standing subagent tool blocker). Soak: 2 of 4 segments frozen-reconciled (3,600 s, 90,894 frames, 0 CRC/decode failures; seg 2 clean, seg 1 F2b-only); segments 3–4 reaped by the environment (E1) in their final minutes after clean checkpoints.

**Blocked on Nate (unchanged):** the session itself; B2 grant; audio B1/B3/B4; COMSEG C1/C2; Q1; Q2; WITNESS-REZIP go-ahead. Nothing ran on a console; the red XL received nothing; §0 held throughout.
