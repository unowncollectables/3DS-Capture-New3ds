# 3DS Capture — Shift 7, Lane C: Triage Standby Re-Check

**Status: DONE — parser re-checked against the FINAL staged packages, two dialect drifts found and fixed additively, selftest 42/42. Nothing run on a console. Reply drafts in `REPLY-DRAFTS.md` (record only, NOT sent).**
Date: 2026-12-13 (Shift 7). Lane home: `~/workspace/3ds-capture/lanes/s7-triage/`

---

## 1. Method — what "final packages as staged tonight" means here

The dialects were checked against the **binaries inside the staged zips**
(`test-package-5/test-package-5-sd.zip`, `test-package-6/test-package-6-sd.zip`,
`test-package-2/test-package-2-sd.zip`), by extracting them and reading the
log format strings out of the binaries themselves (`strings`), then comparing
every format against the three parsers the runner uses:

- `lanes/s5-triage/session_triage.py` (incl. its `parse_launcher()`)
- `lanes/s2-hwcards/parse_capture_log.py` (imported by the runner)
- `lanes/s4-polish/calibrate.py` (imported by the runner)

The current source trees were **not** used as the dialect reference, because
they have moved ahead of the staged binaries (see §4). The staged zips are
what Nate runs tonight, so the staged binaries are the ground truth.

Verified clean, no change needed:

- **probe2 (`app-probe.log`)** — all 77 `3DSCAP` format strings in the staged
  `probe2.3dsx` are accounted for: PATH / PROBE VERDICT / SELFTEST / DSP
  VERDICT / FB / census lines are parsed, and every remaining `PROBE2` /
  `PROBE` / `DSP` evidence line lands in the parser's evidence catch-all,
  never in unparsed. The staged BOOT line's extra `vehicle=%s` field is
  handled (the BOOT regex is a search, not a full-line match), and the
  build string is `probe-2`, as the runner expects.
- **launcher (`launcher.log`)** — the staged binary emits exactly the lines
  `parse_launcher()` covers: `LAUNCHER BOOT … (append)`, `REFRESH status
  re-probed`, `LAUNCHER EXIT via START (clean)`, and
  `<ACTION> result=0x%08lX OK|FAILED` for PMAPP_INIT, START
  PMAPP_LaunchTitle, STOP PMAPP_TerminateTitle, START_SKIPPED_PM_NOT_CONNECTED,
  STOP_SKIPPED_PM_NOT_CONNECTED. No drift.
- **spike2 (`spike2.log`)** — FRAME (with `enc_ticks`), TICK (incl. the
  staged build's extra `top_enc_bytes`/`bottom_enc_bytes`/`top_enc_ms`/
  `bottom_enc_ms` fields — calibrate.py's key=value parsing ignores extras),
  and `CLEAN EXIT via START frames_total=…` (the staged wording; the parser
  keys on the `CLEAN EXIT` prefix + key=value pairs, so the extra
  `via START` / `frames_total` are handled) all parse. One drift found —
  see §2.

## 2. Dialect drift found and fixed (additive only)

### Drift 1 — Package #6 module: `NET discovery probe answered` was unparsed

The staged module (`00040130000CAA02.cxi`) emits
`3DSCAP NET discovery probe answered src=%s` every time it answers a
discovery probe. `parse_capture_log.py`'s NET regex requires `state=`, so
this line fell into `unparsed_3dscap`. Verdict-neutral (no stage reads it),
but on any real run where the viewer discovered the console, the verdict
sheet would have reported phantom "unparsed" lines and the clean-run
accounting would have been wrong.

**Fix (additive):** new `RE_NET_DISCOVERY` pattern in
`lanes/s2-hwcards/parse_capture_log.py`; the line is recorded as a net
event with state `DISCOVERY_ANSWERED`. No existing pattern, verdict, or
output changed.

### Drift 2 — Package #2 spike: `DROP … reason=no-encoder` counted unknown

The staged spike2 binary emits `DROP screen=%s counter=%lu
reason=no-encoder` (no `enc_ms`/`enc_ticks`) when no encoder exists for a
screen. `calibrate.py` only recognised DROP lines carrying `enc_ms`, so
this line fell through to the unknown-line counter. Verdict-neutral (it
carries no encode-time evidence), but it would have inflated the sheet's
"unknown lines" accounting on exactly the runs where the encoder failed.

**Fix (additive):** in `lanes/s4-polish/calibrate.py`, the DROP branch now
matches every DROP line; lines without `enc_ms` are accounted as known
and (as before) never added to the encode stats.

### Regression proof

Two new selftest cases in `lanes/s5-triage/selftest_session_triage.py`
use line formats copied from the staged binaries (full staged-dialect
`capture.log` incl. the discovery-answered, LADDER, CONFIG-warn-suppressed
and MEM 1409336 lines; staged-dialect `spike2.log` with the
`CLEAN EXIT via START` wording and a `DROP … reason=no-encoder` line):

- `python3 lanes/s5-triage/selftest_session_triage.py` → **SELFTEST PASS (42/42)** (was 40/40; +2 staged-dialect cases, all 40 original cases unchanged and green; both new cases assert zero unparsed/unknown).
- `python3 lanes/s2-hwcards/parse_capture_log.py --selftest` → **34/34 PASS** (unchanged).
- `python3 lanes/s4-polish/calibrate.py synthetic-spike2.log` → unchanged output (CPI 1.43, unknown=0).

## 3. Forward-looking note (NOT tonight's dialect — no action taken)

The current source trees have drifted **ahead** of the staged binaries:
`module-stream/source` now emits `CONFIG … ladder=%s`, STATS lines with
trailing `log_dropped=/log_lost_bytes=/log_write_failed=` fields,
`LADDER from=%s to=%s`, and a `3DSCAP LOGLOSS …` line; the Shift-6 probe2
backport (`lanes/s6-probe2-backport/patched/`) adds
`3DSCAP PROBE2 logloss …` lines. None of these strings are in tonight's
staged binaries (verified by `strings`), and the backport record itself
says the rebuild was deliberately not folded into the frozen packages.
If any of those builds is ever re-staged, re-run this lane's check first:
the CONFIG/STATS/LADDER changes happen to still parse, but `LOGLOSS`
would land in unparsed and would need the same additive treatment.

## 4. Branch-table coverage verdict

**Verdict: COMPLETE, with the supplement in §4.3.** Every verdict the
runner can emit has (a) a row in the SESSION-CARD branch table, the
probe-2 addendum, or DRY-RUN.md, or (b) a supplement row below — and in
all cases a named next action in the runner's NEXT STEPS priority order.

### 4.1 Stage 1 — `app-probe.log` (Package #5)

| Runner verdict | Table row | Named next action |
|---|---|---|
| CAPTURE-PATH-WORKS, route DIRECT-READ (bit31-pixels) | SESSION-CARD Stage-1 row 1; addendum §2/§3 | That mechanism becomes the design path, subject to the same result in the CXI vehicle |
| CAPTURE-PATH-WORKS, route STATIC-WINDOW | SESSION-CARD row 1; addendum §2/§3 | Same; RSF line is the CXI mechanism, its own run decides it |
| CAPTURE-PATH-WORKS, route GX-TRANSFER | SESSION-CARD row 1 (GX-only combined reading); addendum §3 | O3 transfer-based design is the only proven shape |
| CAPTURE-PATH-WORKS, route BACKDOOR-ONLY | Addendum §2 (backdoor: app-only, never the CXI plan); runner NEXT STEPS caution bullet | Proceed to a desk design for a CXI-viable path — never build on the backdoor |
| DISCOVERY-ONLY (gsp-info WORKS, no pixel path) | Addendum §3 combined row (gsp + regs-denied); **supplement row S1-a below** | Desk interrogation of the denied/faulted pixel-path evidence before any new run is proposed |
| ALL-DENIED — PHASE 1 STOPS | SESSION-CARD row 2; addendum §3 last row | Phase 1 stops; desk work only for a new path; session continues to Stages 2–3 |
| TRUNCATED (O8) | SESSION-CARD row 3; addendum §1.3/§2 | Evidence before the truncation stands; a revised probe skipping the faulting step may be proposed — never re-run unchanged |
| NO-LOG | SESSION-CARD row 4 | Report "no app-probe.log was created" (died at/before SD bring-up); session continues |
| UNRECOGNISABLE | **Supplement row S1-b below** | Re-send the log (NEXT STEPS: RE-SEND THE LOGS) |
| Per-path results (7 paths × WORKS/DENIED/FAULTED/SKIPPED) | Addendum §2, complete | Per-row next actions in the addendum / `PATH_MEANING` |
| Combined readings (7 combos) | Addendum §3, complete | Per-row readings in the addendum |
| Base O-branch + O6/O7/O9 overlays; DSP C1 branches | DRY-RUN.md (O1–O9, DSP C1) | `NEXT_ACTIONS` / `DSP_NEXT_ACTIONS` in the parser |

### 4.2 Stage 2 — `capture.log` + `launcher.log` (Package #6)

| Runner verdict | Table row | Named next action |
|---|---|---|
| VEHICLE-WORKS | SESSION-CARD Stage-2 row 1 | Vehicle proven; real capture drops in once Stage 1's mechanism is proven in the CXI vehicle |
| VEHICLE-WORKS-STOP-UNTESTED | **Supplement row S2-a below** | Fold a stop check into the next run; do not re-run this one for it |
| STREAMED-BUT-STOP-FAILED | SESSION-CARD row 5 (X does not stop it) | Desk-check the TerminateTitle Result code before the design rides this vehicle |
| LAUNCHED-NOT-STREAMED | **Supplement row S2-b below** | PC-side discovery/viewer connection check; capture route unaffected |
| MODULE-INERT | SESSION-CARD row 4 (reason token names the step) | The `reason=` token is the desk task; launch half proven, module half not |
| MODULE-BOOT-INCOMPLETE (O8-class) | SESSION-CARD row 3, by extension (module died early); runner NEXT STEPS safety branch | Safety first: removal list, verify stock boot, report where it stopped |
| LOADER-STEP-FAILURE (START OK, no capture.log) | SESSION-CARD row 3 | Report the exact shape; desk work separates loader vs early module death |
| LAUNCH-FAILED (PMAPP_INIT/START FAILED or SKIPPED, no capture.log) | SESSION-CARD row 2 | Desk diagnosis against the Result code + session-start checks (Luma ≥13.0 from SD, external FIRMs/modules ON, no leftover caa01 CXI); do not re-run blind |
| NO-LOG (O8-class, both logs absent) | SESSION-CARD final checklist (missing log is a result) | Safety first (NEXT STEPS priority 1) |
| CAPTURE-LOG-UNRECOGNISABLE | **Supplement row S2-c below** | Re-send the log (NEXT STEPS: RE-SEND THE LOGS) |
| Residency failures (stream dies on game launch / HOME trip, no-op A kills it, stream after reboot with no tap) | SESSION-CARD row 5 | Nate's step note + the logs are the evidence; each failure is its own desk task; none blocks Stage 3 |
| STATS `cpu_frac` > 0.25 in a window | SESSION-CARD row 6 | Budget finding against the module build, reported with the log — not a session failure |

### 4.3 Stage 3 — `spike2.log` (Package #2)

| Runner verdict | Table row | Named next action |
|---|---|---|
| CALIBRATED — bracket LOW (~1.00) / CENTRAL (~1.35) / HIGH (~1.75) | SESSION-CARD Stage-3 row 1 | Calibrated ladder replaces the QEMU estimates; design is capped at the honest (SUSTAINABLE) rungs |
| CALIBRATED — bracket BELOW (<0.85) / ABOVE (>2.05) | Runner `cpi_bracket()`; **supplement row S3-a below** | Same, with the out-of-bracket flag stated plainly — the anchors were a model, the measurement outranks it |
| CALIBRATED-DEGRADED (no `enc_ticks` / no TICK / no CLEAN EXIT / one screen missing / BOOT absent) | SESSION-CARD rows 2–3 | CPI stands; each missing piece is named and folded into the next spike2 run |
| NO-LOG | SESSION-CARD final checklist (missing log is a result); runner NEXT STEPS | Proceed on capture, hold the ladder — no rung may be quoted as hardware-honest |
| UNCALIBRATABLE | SESSION-CARD row 4 | Report the log as-is plus Nate's one line on what the viewer showed — that line is then the only encoder evidence |

### 4.4 Supplement rows (branches the logs can express that the SESSION-CARD table does not name explicitly)

These rows close the coverage gap without editing Nate's card mid-session.
Each also has its named next action in the runner's NEXT STEPS.

| ID | Branch | What it means | Named next action |
|---|---|---|---|
| S1-a | Stage 1 DISCOVERY-ONLY | GSP address discovery works, every pixel path denied/faulted/skipped. Discovery survives; pixel access is the open question. | Desk task: interrogate the pixel-path evidence (`gx src_kind=`, census lines, per-path reasons) before proposing any new hardware run. |
| S1-b | Stage 1 UNRECOGNISABLE | `app-probe.log` exists but has no BOOT line: corrupt, truncated to nothing, or the wrong file. No per-path verdict can be read. | Ask Nate to re-copy the file whole and unedited from the SD card and re-run the runner. No new hardware run. |
| S2-a | Stage 2 VEHICLE-WORKS-STOP-UNTESTED | Launched, resident, streamed — but no STOP line in `launcher.log` (stop step not attempted, or that log not sent). | Fold a stop check into the next run. Do not re-run this session just for that. |
| S2-b | Stage 2 LAUNCHED-NOT-STREAMED | Module booted and reached LISTENING, but no client connected and no STATS frames. | Check the PC side first (viewer, discovery, same Wi-Fi, correct IP), then the module's NET lines. The Stage 1 capture route is unaffected. |
| S2-c | Stage 2 CAPTURE-LOG-UNRECOGNISABLE | `capture.log` exists but has no BOOT line: corrupt or the wrong file. | Re-copy whole from the SD card and re-run the runner. `launcher.log` still verdicts the launch step on its own. |
| S3-a | Stage 3 CPI outside the modelled brackets (<0.85 or >2.05) | The hardware is faster/slower than every anchor the QEMU model offered. The ladder is re-priced at the measured CPI either way; an above-bracket result will honestly shrink the honest-rung list. | Quote only the rungs SUSTAINABLE at the measured CPI; name the out-of-bracket flag in the report to Nate so the number is not mistaken for a parser error. |

## 5. Standby state

- Runner invocation is unchanged (see SESSION-CARD appendix). When the
  four logs land, turnaround is: run the runner → read the sheet against
  `REPLY-DRAFTS.md` → send the matching draft (filled with the sheet's
  numbers). Minutes, not a shift.
- Drafts were **not** sent anywhere. Nothing ran on a console.

*End of lane record.*
