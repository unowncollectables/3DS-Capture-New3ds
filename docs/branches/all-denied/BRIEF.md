# BRANCH: all-denied — no capture path works (complete log)

**Status: BRIEF-ONLY + pre-built re-run configs. No streamer
artifact exists for this branch and none should be built.**
Cold-executable.

## Activation — the exact log lines

A **complete** `app-probe.log` (PATH lines and PROBE VERDICT both
present — if they are absent, this is the truncated-faulted
branch, not this one) in which no PATH line is WORKS:

```
3DSCAP PATH name=bit31-regs result=DENIED reason=<nonzero|align|range|stable|coherent>
3DSCAP PATH name=bit31-pixels result=SKIPPED reason=no-valid-address
3DSCAP PATH name=static-window result=SKIPPED reason=no-valid-address
3DSCAP PATH name=gsp-info result=<DENIED|SKIPPED> …
3DSCAP PATH name=gx-transfer result=<DENIED|SKIPPED|FAULTED> …
3DSCAP PATH name=backdoor result=<DENIED|FAULTED|SKIPPED> …
3DSCAP PROBE VERDICT fb_access=none … outcome=O1
```
(`outcome=O2` — addresses unobtainable — and `outcome=O5` —
addresses known, no read path — are read with this branch; the
follow-ups below split on the `bit31-regs reason=` token.)

## 1. The standing conclusion (triage addendum §3)

"No capture path in the vehicle with the widest grants; a
sysmodule result can only be narrower — **Phase 1 stops** on this
evidence unless desk work finds a new path." The follow-ups below
are that desk work, in order. **No memory scanning** is ever the
next step (addendum §2, bit31-regs DENIED row) — it is named here
so a fresh lane does not invent it.

## 2. Desk work, in order (no console needed)

1. **Classify by the regs reason token:**
   - `nonzero` / `align` / `range`: the register values themselves
     are implausible → suspect the register offsets or the window
     base, not the console. Cross-check every PDC offset in
     probe2's `main.c` against `lanes/s3-rosalina/ROSALINA.md` and
     the NTR source notes (`research/`); a single transposed
     offset produces exactly this signature. Deliverable: a desk
     memo naming any discrepancy, or stating "offsets verified,
     no discrepancy found" with the sources cited.
   - `stable` / `coherent`: values move or alias → suspect the
     sanity rules (100 ms window, top≠bottom≠right checks) being
     wrong for this console state (e.g. 3D slider state changing
     the right-eye registers). Deliverable: memo + a proposed
     sanity-rule change, as a *probe-source patch proposal* —
     Nate approves any probe change before a re-run.
2. **Read the SVC census lines** (`3DSCAP SVC name=…`): if
   `gsp::Gpu` was DENIED at the session layer, gsp-info/gx
   SKIPPED lines carry no mechanism evidence at all — say so, and
   the desk question becomes a grants question for the memo.
3. **Check the V1 census lines** (`PROBE2 census … label=bit31-regs
   / static-vram`): `mapped=no` on both in the app vehicle is
   itself the headline — the windows are not mapped for user
   processes under this Luma configuration; the memo should say
   whether the CXI vehicles' exheader-requested mapping (static)
   remains untested by this log (it does — the app census cannot
   speak for it, addendum §2).

## 3. Pre-built re-run configs (in `configs/`)

For use **only if Nate orders a re-run** (his word; the no-retest
rule means a lane never re-runs on its own initiative):

- `configs/config-desk-recheck.txt` — `probe_paths=V1,V2,V5,V8`:
  census + registers + GSP-info + secondaries only. Skips the
  pixel/GX/backdoor steps and the 60-second DSP wait, so the
  recheck is fast and cannot fault at V9. Use after a §2.1 probe
  patch, or to confirm a regs-reason classification.
- `configs/config-dsp-only.txt` — `probe_paths=V7,V8`: isolates
  the audio question from the capture failure (see
  `../dsp-audio/BRIEF.md` D4).

Each is Package #5's config with only the `probe_paths=` line
changed (diff-verified against `test-package-5/sd/3ds-capture/
config.txt`). Packaging either into a test package is post-decision
work: new package folder, verifier gates, card edit naming the
subset — none of that is done here.

## 4. What gets recorded

The session record gains: the six PATH lines, the §2 classification
memo, and the Phase-1-stops statement (or the specific new path
desk work found, with its evidence). The synthetic-capture streamer
(Package #6) and Spike #2 (#2) are unaffected — the session plan's
stage-independence rule already covers this: a negative Stage 1
does not stop the sitting.
