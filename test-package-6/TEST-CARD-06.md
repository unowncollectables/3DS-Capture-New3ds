# TEST PACKAGE #6 — Option B Vehicle Test (one tap per boot: launch, residency, streaming)

**DEV UNIT ONLY — the Mario-edition dev unit. Do NOT put this on the red launch-day New 3DS XL — it is excluded from this test, by name.**
The red XL only ever gets proven things; this is the first run of the Option B launch vehicle.

## What this run answers

1. One question: **does the Option B vehicle work end to end?** The capture module now has its own identity (`00040130000CAA02`) and sits inert on the SD card until you tap Start in a small launcher app — then it should stay resident for the whole session (HOME menu, games, everything) and stream to the PC until you tap Stop. This package tests **the vehicle: launch, residency, streaming**. Nothing is replaced or patched anywhere — that was the Option B promise, and step 9 checks it.
2. **What you will see on the PC viewer is the module's SYNTHETIC test pattern** — colour bars, a sweeping bar, a bouncing box, a counter — not your real screens. That is deliberate: real screen capture is Package #5's question, and it is **still open**. This run proves the launch/residency/streaming vehicle that the real capture will later ride in.
3. SD card only. Nothing is installed — no CIA, nothing written to the console. Deleting the files (step 18) and rebooting returns a completely stock console.
4. Both artifacts in this package passed the §0 safety audit (`AUDIT-5.md`, signed CLEAN-WITH-NOTES): the module's only services are `srv:` / `fs:USER` / `soc:U` with SD-only file access, and neither file contains any stock title ID.

## Before you start

5. Prerequisites on the dev unit — check these in the Luma config (hold SELECT at boot):
   - Luma **≥ 13.0**, booting **from the SD card**.
   - **"Enable loading external FIRMs and modules" — ON.** This is the one setting this package needs.
   - **"Enable game patching" does NOT need to change** — leave it wherever you already have it; this launch path doesn't use it.
6. **Pre-step — clean the sysmodules folder:** if `/luma/sysmodules/` still holds a leftover `3dscapture.cxi` or `00040130000CAA01.cxi` (from Packages #3/#4), delete it. Those packages stay **un-run** — #3/#4 are DO-NOT-RUN and this package does not change that. (The old files are inert, but keep the folder clean so only one capture module is ever present.)

## Run the test

7. Extract `test-package-6-sd.zip` to the **root of the dev unit's SD card**. It places exactly three files:
   - `/luma/sysmodules/00040130000CAA02.cxi` — the capture module, under its own title ID
   - `/3ds/3dscapture-launcher/3dscapture-launcher.3dsx` — the launcher app
   - `/3ds-capture/config.txt` — the module's default config

   (plus the two bookkeeping files `PLACEMENT.txt` and `REMOVAL.txt` at the card root.)
8. Put the SD card back in the dev unit and boot it normally, with the PC viewer ready.
9. **Confirm NO stream before the tap.** Boot to the HOME menu and check the PC viewer: nothing should be streaming. That silence is the Option B promise — the module does not start by itself at power-on, ever.
10. Open the **Homebrew Launcher** and run **3dscapture-launcher**.
11. Press **A** (Start capture). The launcher shows the Result code — success reads "capture started (capture was already running or started - PM success covers both)". Then press **START** to exit the launcher back out.
12. **Check the PC viewer:** the module's synthetic test pattern should now be streaming (top-screen feed: colour bars with a sweeping white bar and a bouncing orange box). If the viewer needs the console's address, the module also answers discovery probes as in the earlier spike packages.
13. **Residency check:** launch any game, play for a minute, then press HOME and return to the menu. Go back to the PC viewer — **the stream should still be alive**, untouched by the game launch and the HOME trip.
14. **No-op check:** reopen the Homebrew Launcher and the capture launcher, press **A** again. This should be a harmless no-op — same success wording, stream uninterrupted.
15. **Stop check:** in the launcher, press **X** (Stop capture), then **START** to exit. Check the PC viewer: **the stream should end.**
16. **Reboot check:** reboot the console. Confirm again that **no stream appears** until the launcher is opened and A is tapped — one tap per boot, every boot.
17. **If anything fails at any step** — a FAILED Result code in the launcher, no stream, a stream that dies early: note which step, and send the logs anyway (next section). The logs are written as things happen, so even a failed run says where it stopped.

## Send back

18. Send back **both** logs, whole and unedited:
    - **`sdmc:/3ds/3dscapture-launcher/launcher.log`** — what the launcher did, with every Result code.
    - **`sdmc:/3ds-capture/capture.log`** — what the module said about itself (boot block, `NET state=LISTENING`, `SELFTEST` line, `STATS` lines while you were connected).

## Complete removal list

19. Power off, mount the SD card on a PC, and delete:
    - `/luma/sysmodules/00040130000CAA02.cxi`
    - `/3ds/3dscapture-launcher/` (the `.3dsx` and its runtime-created `launcher.log`)
    - `/3ds-capture/` (`config.txt` and the runtime-created `capture.log`)
    - `/PLACEMENT.txt` and `/REMOVAL.txt` at the card root

    Then reboot. Removal is just the delete-list plus a reboot = stock: nothing was ever installed, and with the files gone there is not even a launchable title ID left.
