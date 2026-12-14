# TEST PACKAGE #3 — Sysmodule Probe #1 (Phase 1 framebuffer-access probe)

**DEV UNIT ONLY — the Mario-edition dev unit. Do NOT put this on the red launch-day New 3DS XL — it is excluded from this test, by name.**
The red XL only ever gets proven things; this probe is the opposite of proven — it is the experiment that finds out whether a standalone sysmodule can read the framebuffers at all.

## What this probe is

1. A tiny system module (`3dscapture.cxi`) that Luma3DS loads from the SD card at boot. At boot it measures four things and writes the results to a log file: which services it was granted, whether it can learn the framebuffer addresses and read live frame data, how much memory the sysmodule pool grants, and when the network service becomes available. It then parks, inert.
2. **Plainly: the probe opens no network listener and streams nothing. It only measures and logs.** There is no viewer step in this test, and nothing to connect to.
3. SD card only. Nothing is installed, nothing is written anywhere except its own log file on the SD card. Deleting its files (step 10) returns a completely stock boot.

## Before you start

4. Use the Mario-edition dev unit, with its existing Luma3DS setup exactly as-is. There is nothing else to install — no CIA, no extra app, no settings change.
5. Check `/luma/sysmodules/` on the dev unit's SD card first: **no other capture CXI may be in that folder at the same time.** The stream-module build shares this probe's program ID and must not coexist with it — if a `3dscapture.cxi` is already there from another test, delete it before copying this one on.
6. This package was machine-checked before shipping: `verify_package2.py` PASS on both the folder and the zip (including its sysmodule checks), and `tools/verify_package.py` PASS as a cross-check — zero violations.

## Run the test

7. Extract `test-package-3-sd.zip` to the **root of the dev unit's SD card**. It places exactly two files:
   - `/luma/sysmodules/3dscapture.cxi`
   - `/3ds-capture/config.txt`
   
   (plus the two bookkeeping files `PLACEMENT.txt` and `REMOVAL.txt` at the card root.)
8. Put the SD card back in the dev unit and boot it normally. Then wait about **1 minute** — the probe does its measuring at boot and needs no input from you.
9. What success looks like: **the console boots normally to the HOME menu, exactly as usual.** The probe is invisible — no icon, no menu, no on-screen sign. That is the expected result, not a failure. The evidence is the log file (next step). If you like, open a game for a moment while the probe is resident — the log also records whether the framebuffer addresses move when a title launches — then power off.

## Send back

10. The whole file **`/3ds-capture/capture.log`** from the SD card (on the card it is `sdmc:/3ds-capture/capture.log`). It is short — send all of it, unedited. Its last lines are the payoff: a `PROBE VERDICT` line (which read path worked, memory OK or not, network timing, an outcome code) and a `SELFTEST` line (`PASS`, `DEGRADED`, or `INERT`, with a reason). Even a log that ends mid-way is useful evidence — send it as-is.

## If anything looks wrong at boot

11. Power the console off. Remove the SD card. On a PC, delete the two placed items:
    - `/luma/sysmodules/3dscapture.cxi`
    - the `/3ds-capture/` folder (this removes `config.txt` and `capture.log`)
    
    Reinsert the SD card and boot. The console is stock — Luma finds no capture module to load, and nothing else was ever touched. (Booting with the SD card left out also works: the module's only copy is on the card.)

## Complete removal list

12. Delete from the SD card:
    - `/luma/sysmodules/3dscapture.cxi`
    - `/3ds-capture/config.txt`
    - `/3ds-capture/capture.log` (created at runtime by the probe — not in the zip, but it is yours to delete; the probe recreates it next boot if the module is still present)
    - `/PLACEMENT.txt` and `/REMOVAL.txt` at the card root
    
    Reboot. Nothing remains anywhere.
