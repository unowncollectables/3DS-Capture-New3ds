# TEST PACKAGE #5 — probe2 Path Battery (app vehicle: every capture path, one run)

**DEV UNIT ONLY — the Mario-edition dev unit. Do NOT put this on the red launch-day New 3DS XL — it is excluded from this test, by name.**
The red XL only ever gets proven things; this probe is an experiment.

## What this run answers

1. One run of one homebrew app executes the **whole capture-path battery (steps V0–V9)** and writes **per-path verdicts in one log**: can this console's framebuffers be reached by reading the display registers through the bit-31 window, by reading the pixels themselves through that window, through the static VRAM window, by asking GSP for the capture addresses with no GPU right held, by a GX display transfer into the app's own memory, and — app-only, last — by the kernel backdoor copy. Each path gets its own verdict line (`WORKS` / `DENIED` / `FAULTED` / `SKIPPED`), so one session answers every capture path at once instead of one package per question.
2. The honest context, in two sentences: the sysmodule packages #3 and #4 turned out to be **unlaunchable in that shape** (nothing ever loads a novel-ID module from the sysmodules folder at boot — they are DO-NOT-RUN, don't use them), so this app asks the same questions in a shape that definitely runs, under the Homebrew Launcher. Nothing in this package installs or boots with the console, and the sysmodule (CXI) version of this same probe is **not** in this package — it exists and is audited, but it waits on a separate launch-vehicle decision.
3. SD card only. Nothing is installed, nothing is written anywhere except the probe's own log file on the SD card. Deleting its files (step 15) removes it completely — nothing else exists.
4. This package was machine-checked before shipping: `verify_package2.py` PASS on both the folder and the zip, zero violations and zero warnings, and the original v1 verifier cross-check PASS. The app itself is the §0-audited probe2 build (`probe2.3dsx`, SHA-256 `af409f88…`).

## Before you start

5. Use the Mario-edition dev unit, with its existing Luma3DS setup and Homebrew Launcher exactly as-is. There is nothing to install — no CIA, no sysmodule, no settings change.

## Run the test

6. Extract `test-package-5-sd.zip` to the **root of the dev unit's SD card**. It places exactly two files:
   - `/3ds/probe2/probe2.3dsx`
   - `/3ds-capture/config.txt` (the battery's config: defaults, with `probe_paths=all` — every step runs)

   (plus the two bookkeeping files `PLACEMENT.txt` and `REMOVAL.txt` at the card root.)
7. Put the SD card back in the dev unit and boot it normally, then open the **Homebrew Launcher**.
8. Run **probe2** from the Homebrew Launcher list.
9. **What you'll see while it runs:** almost nothing — this probe has no screen of its own; the display may sit dark or unchanged while it works, and that is expected, not a failure. It takes a while (one step waits about a minute on purpose; give it **at least 2 full minutes**, don't power off). **You know it's done when the app exits on its own and you're back at the Homebrew Launcher list.**
10. **DSP note:** the battery includes the DSP audio step (V7), but in this app vehicle its readings are **opportunistic evidence only — not the audio verdict**. No sound arrangement is needed: don't set anything playing for this run.
11. **If the app errors out** or drops back to the Homebrew Launcher early: the log is written line by line as it goes, so it still names the last attempt it made — **send it anyway**, exactly as it is.
12. **If the console reboots right at the very end:** that is the last step's (V9, the backdoor copy) known risk point, and everything before it is already saved in the log — **send the log**; that ending is itself an answer.

## Send back

13. The whole file **`/3ds-capture/app-probe.log`** from the SD card (on the card it is `sdmc:/3ds-capture/app-probe.log`). Send all of it, unedited. The payoff is near the end: one `PATH` line per capture path with its verdict, then the `PROBE VERDICT` / `SELFTEST` lines. (This package never creates a `capture.log` — `app-probe.log` is the only log it makes.)

## Complete removal list

14. There is no uninstall step and nothing to undo at boot — the app only ever ran when you launched it. To remove the package between runs, use step 15.
15. Delete from the SD card:
    - `/3ds/probe2/probe2.3dsx` (and the now-empty `/3ds/probe2/` folder)
    - `/3ds-capture/config.txt`
    - `/3ds-capture/app-probe.log` (created at runtime by the app — not in the zip, but it is yours to delete)
    - `/PLACEMENT.txt` and `/REMOVAL.txt` at the card root

    Nothing remains anywhere — nothing else was placed, and nothing was ever written outside the SD card.
