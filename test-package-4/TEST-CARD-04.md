# TEST PACKAGE #4 — DSP-Tap Probe (Phase 4 entry probe: can the module hear the DSP?)

**DEV UNIT ONLY — the Mario-edition dev unit. Do NOT put this on the red launch-day New 3DS XL — it is excluded from this test, by name.**
The red XL only ever gets proven things; this probe is an experiment — it finds out whether a standalone sysmodule can read the DSP's audio output memory at all.

## What this test answers

1. One question, plainly: **can the module hear the DSP's output without touching it?** The console's mixed game audio lives in two small shared-memory areas the DSP chip writes its finished stereo mix into. This probe tries to *read* those areas — read-only, no audio service, no ownership, no writes — and logs what it finds: whether the read is allowed at all, whether the DSP's frame counter in the area is advancing, and whether the output samples are live (changing, non-silent) while a sound plays.
2. The module is the Phase 1 probe from Test Package #3 with **one extra step bolted on after its normal sequence** (its log's first line says `build=probe-1+dsp1`, so the two probes' logs can never be confused). Its service grants are byte-for-byte the probe's original set — no audio service was added. If the read works with no new grants, Phase 4 audio stays on the table; if the read is denied, that is a clean, final answer too, and just as valuable.
3. **This package REPLACES Test Package #3 on the card — it does not coexist with it. Package #4 is the current one to run; #3 is superseded — do not run it instead.** Same program ID, same filename (`/luma/sysmodules/3dscapture.cxi`): only one capture CXI may be in `/luma/sysmodules/` at a time. If Package #3's module is still on the card, delete it (or let this package's file overwrite it — same path, it *is* the replacement).
4. SD card only. Nothing is installed, nothing is written anywhere except the probe's own log file on the SD card. Deleting its files (step 12) returns a completely stock boot.

## Before you start

5. Use the Mario-edition dev unit, with its existing Luma3DS setup exactly as-is. There is nothing else to install — no CIA, no extra app, no settings change.
6. Check `/luma/sysmodules/` on the dev unit's SD card first: **no other capture CXI may be in that folder at the same time** (see point 3 — this package replaces Package #3's module; do not rename or keep both).
7. This package was machine-checked before shipping: `verify_package2.py` PASS on both the folder and the zip (including its sysmodule checks), zero warnings.

## Run the test

8. Extract `test-package-4-sd.zip` to the **root of the dev unit's SD card**. It places exactly two files:
   - `/luma/sysmodules/3dscapture.cxi`
   - `/3ds-capture/config.txt`
   
   (plus the two bookkeeping files `PLACEMENT.txt` and `REMOVAL.txt` at the card root.)
9. Put the SD card back in the dev unit and boot it normally. The console should boot to the HOME menu exactly as usual — the probe is invisible; that is expected, not a failure.
10. **Sound setup — this is the part only you can do:** as soon as the HOME menu is up, start something with a **known, continuous, identifiable sound** and let it play: a game's steady music track is enough; a homebrew audio player playing a recognisable song is even better. Keep it playing, uninterrupted, for a full **2 minutes**. The probe samples the DSP areas once at boot, again a blink later, and again after about a minute — the sound needs to be playing across that whole window so the log can show the samples alive while the counter advances.
11. **Your ears are part of the verdict:** the sound must stay clean the entire time. If it glitches, stutters, or drops in any way you could connect to the probe running, that is a FAIL worth reporting even if the log looks perfect — say so when you send the log back. After the 2 minutes, power off.

## Send back

12. The whole file **`/3ds-capture/capture.log`** from the SD card (on the card it is `sdmc:/3ds-capture/capture.log`). Send all of it, unedited — plus one line from you: **was the sound audibly undisturbed, yes or no.** The payoff is near the end: the original probe's `PROBE VERDICT` / `SELFTEST` lines, then the new `3DSCAP DSP …` lines ending in a `DSP VERDICT` line (`tap=DENIED`, or `tap=READABLE` with a branch naming what the samples did). Even a log that ends mid-way is useful evidence — send it as-is.

## If anything looks wrong at boot

13. Power the console off. Remove the SD card. On a PC, delete the two placed items (this is the complete-removal procedure in DESIGN.md §0.5, reproduced here in full):
    - `/luma/sysmodules/3dscapture.cxi`
    - the `/3ds-capture/` folder (this removes `config.txt` and `capture.log`)
    
    Reinsert the SD card and boot. The console is stock — Luma finds no capture module to load, and nothing else was ever touched. (Booting with the SD card left out also works: the module's only copy is on the card.)

## Complete removal list

14. Delete from the SD card:
    - `/luma/sysmodules/3dscapture.cxi`
    - `/3ds-capture/config.txt`
    - `/3ds-capture/capture.log` (created at runtime by the probe — not in the zip, but it is yours to delete; the probe recreates it next boot if the module is still present)
    - `/PLACEMENT.txt` and `/REMOVAL.txt` at the card root
    
    Reboot. Nothing remains anywhere.
