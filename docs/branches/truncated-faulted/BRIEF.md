# BRANCH: truncated-faulted — the log ends mid-battery (a step faulted)

**Status: BRIEF-ONLY + pre-built skip-configs. Nothing to build.**
Cold-executable.

## Activation — the exact signature

`app-probe.log` has **no PATH lines and no PROBE VERDICT** (the
parser's truncation rule, triage addendum §1.3). The last
`3DSCAP PROBE2 try=` line names the step that was running. Base
triage branch: **O8**. Special case: a log ending exactly at

```
3DSCAP PROBE2 POINT OF NO RETURN step=V9 method=svcCustomBackdoor svc=0x80
```
means the console rebooted/faulted at the backdoor call — Test
Card #5 step 12 already tells Nate this ending is itself an
answer, and everything before V9 in the log stands as evidence.

## 1. Per-fault-site follow-up

| Log ends at | Verdict for that path | Follow-up |
|---|---|---|
| V2 try line (`try=bit31-regs`) | bit31-regs = FAULTED (denied-by-behaviour) | Desk-check offsets (all-denied BRIEF §2.1) **and** the skip-V2 config below for any Nate-ordered re-run. Never re-run the battery unchanged. |
| V3 try line (`try=pixel-read method=bit31`) | bit31-pixels = FAULTED; bit31-regs evidence above the truncation still stands | Skip-V3 config; the static/GX questions remain open and the re-run answers them. |
| V4 try line (`try=pixel-read method=static-window`) | static-window = FAULTED; V2/V3 evidence stands | Skip-V4 config. Note for the record: a fault here in the *app* vehicle does not speak for the mapping CXI. |
| Inside V7 (a `DSP try=`/`DSP read` line, no DSP VERDICT) | dsp = FAULTED; all other paths NOT-REPORTED, evidence lines stand | See `../dsp-audio/BRIEF.md` D4. No skip-config needed unless Nate orders a full re-run (use skip-V9 as well if V9 is also unwanted). |
| V9 POINT OF NO RETURN | backdoor = FAULTED; every completed step's evidence stands; dsp verdict (emitted at V7) stands | Skip-V9 config for any re-run. The battery minus V9 loses nothing else. |
| Anywhere else (V0/V1/V5/V6/V8 try lines, or before the log opens) | Only the faulting step is verdicted; earlier paths are NOT-REPORTED — do not upgrade their evidence lines to verdicts by hand (addendum L2) | Report the exact last line in triage; a re-run proposal goes to Nate with the relevant skip-config. **No log at all** (addendum L1): the app died before SD bring-up — report exactly that sentence. |

## 2. Pre-built configs (in `configs/`)

One per fault site, each = Package #5's config with only
`probe_paths=` changed to every step **except** the faulting one
(triage addendum §2's standing remedy: "revised probe skipping
<step> only, with Nate's go-ahead"):

- `config-skip-V2.txt` — `probe_paths=V1,V3,V4,V5,V6,V7,V8,V9`
  (note: with V2 skipped, V3/V4/V6/V9 will SKIP on
  `no-valid-address` by their own gates — the re-run's value is
  the V5/V7/V8 evidence)
- `config-skip-V3.txt` — `probe_paths=V1,V2,V4,V5,V6,V7,V8,V9`
- `config-skip-V4.txt` — `probe_paths=V1,V2,V3,V5,V6,V7,V8,V9`
- `config-skip-V9.txt` — `probe_paths=V1,V2,V3,V4,V5,V6,V7,V8`

## 3. Gates

- A skip-config re-run happens **only on Nate's explicit word**
  (every addendum row says so; the no-retest rule reinforces it).
  The lane's action on activation is: name the faulting step in
  triage, attach the matching config to the session record, stop.
- Packaging a re-run = new test package (folder, verifier gates,
  card naming the subset and *why this step is skipped*) —
  post-decision work, not done here.
- Never re-run the battery unchanged after a fault: the same step
  faults again and the run buys nothing (addendum §2).
