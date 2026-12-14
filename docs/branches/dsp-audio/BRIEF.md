# BRANCH: dsp-audio — the DSP tap verdict (Package #5 step V7)

**Status: BRIEF-ONLY, plus one check already executed (B2-CHECK.md).
Nothing pre-built on the console side — honestly, per §1.**
The full design already exists and is buildable:
`lanes/s6-audio/AUDIO-DESIGN.md` (packet format, codec, budgets,
governor rules, §9 build steps) + `audio_proto.py` (PC-side
prototype, SELFTEST PASS). This brief is the branch map for the
Package #5 log; it does not restate the design.

## Activation — the exact log lines (and their real weight)

From `app-probe.log` (V7 is folded into probe2 unchanged):

```
3DSCAP DSP VERDICT tap=READABLE branch=C1-PASS-CANDIDATE reason=counter-advancing+samples-live
3DSCAP DSP VERDICT tap=READABLE branch=C1-COUNTER-ONLY reason=counter-advances-but-samples-silent-or-static
3DSCAP DSP VERDICT tap=READABLE branch=C1-UNPROVEN-STATIC reason=counter-not-advancing
3DSCAP DSP VERDICT tap=DENIED branch=C1-FAIL reason=no-area-mapped-readable
```
or the log ending inside a `3DSCAP DSP try=` / `DSP read` line with
no DSP VERDICT (FAULTED).

## 1. Why the Package #5 V7 result cannot unlock a build — by design

Test Card #5 step 10 and AUDIO-DESIGN §1's qualifying-yes rule:
Package #5 is the **app vehicle**, arranges **no sound**, and its
DSP readings are "opportunistic evidence only — not the audio
verdict". The qualifying yes (blocker B3) requires all of: the
**sysmodule vehicle**, verdict `C1-PASS-CANDIDATE`, an identifiable
sound verifiably playing across the 60 s window, and Nate's ears
reporting no disturbance. No configuration of tonight's log
satisfies that. Therefore every sub-branch below ends in planning
or a decision, not a build — that is the honest pre-build state,
and AUDIO-DESIGN §9 is already written to cold-executable depth
for the day B3 is earned.

## 2. Sub-branches — immediate follow-up per V7 outcome

- **D1 — V7 = C1-PASS-CANDIDATE (app vehicle, no sound arranged).**
  Strongest possible planning evidence. Actions: (1) record the
  60 s (counter, tick) drift pair from the log's
  `3DSCAP DSP drift area=<i> fc_start=… fc_end=… tick_start_ms=… tick_end_ms=…`
  lines into the session record and check it against AUDIO-DESIGN
  §5.2's ±0.5% estimator clamp; (2) prepare (do not package) the
  sysmodule-vehicle qualifying run: probe2 CXI + the Package #4
  card's sound arrangement, under the Option B launch shape —
  which first needs the probe CXI's re-TID build (its `…caa01`
  TID panics under LaunchTitle; BRANCH-MAP.md §Vehicle); (3) put
  the B1 (protocol revision), B2 (SVC grant — already checked,
  see B2-CHECK.md: **decision needed**) and B4 (codec listening)
  decisions in front of Nate as one packet.
- **D2 — V7 = C1-COUNTER-ONLY or C1-UNPROVEN-STATIC.** The simple
  tap fails in its simple form (AUDIO-DESIGN §9, closing note).
  Action: decision packet only — a `dsp::DSP`-grant probe variant
  needs Nate's explicit C2 decision before it is even built. No
  lane work until then.
- **D3 — V7 = C1-FAIL (DENIED).** In the app vehicle this is weak
  evidence (grants differ by vehicle). Action: record it; the
  sysmodule-vehicle run from D1 step (2) is still the deciding
  test, but flag to Nate that the app vehicle — the widest-grant
  vehicle — could not map either area, which lowers the prior.
  If the *sysmodule* vehicle later also returns C1-FAIL, Phase 4
  closes with that verdict recorded (AUDIO-DESIGN §9).
- **D4 — V7 FAULTED (log ends inside the DSP step).** Denied-by-
  behaviour for this step in this vehicle; the rest of the
  battery's verdicts stand. Action: record the last DSP line; a
  DSP-isolated re-run config is pre-built at
  `../all-denied/configs/config-dsp-only.txt` (`probe_paths=V7,V8`)
  if Nate wants the step re-asked alone — his call, never a
  lane-initiated re-run (no-retest discipline applies to probe
  configs too: propose, don't assume).
- **D5 — V7 SKIPPED** (`tap=SKIPPED branch=not-run`): cannot
  happen under Package #5's `probe_paths=all`; if it appears, the
  config on the card was not Package #5's — say so in triage.

## 3. What is already done (no verdict needed)

- **B2 SVC check: EXECUTED** — `B2-CHECK.md` in this folder.
  Result: `QueryMemory` present; `Flush/InvalidateProcessDataCache`
  (84/85) **absent** from the streamer's exheader → the exheader
  change is a named Nate decision, bundled into the D1 packet.
- PC side: `audio_proto.py` prototype + selftest (codec, packet
  format, sync engine) — done in Shift 6, needs no verdict.
- The viewer/simulator steps (AUDIO-DESIGN §9 steps 4, 7) are
  PC-only and *could* be built any time, but they implement a
  protocol revision (B1) that is Nate's to adopt first; building
  them pre-adoption would be shelf-ware against an unadopted spec.
  They are therefore brief-only here, by the B1 gate, not by
  missing design.

## 4. Blockers, all Nate's (unchanged from AUDIO-DESIGN §8.3)

B1 protocol revision · B2 SVC grant (checked, decision needed) ·
B3 qualifying probe-yes (sysmodule vehicle + sound + ears) ·
B4 codec listening decision. B5/B6 do not block audio.
