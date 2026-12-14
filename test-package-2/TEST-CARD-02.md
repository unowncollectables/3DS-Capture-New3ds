# TEST PACKAGE #2 — WitnessCast Spike #2 FULL (both screens, JPEG, discovery)

**TARGET: the Mario-edition DEV UNIT only. Do NOT run this on the red launch-day XL.**
The red unit gets this project only after it is proven on the dev unit (graduation rule).

## What this test proves — and what it doesn't
1. This is the integrated Spike #2: one homebrew app that draws its own test pattern on
   **both** screens, grabs both framebuffers, encodes each frame as a JPEG on the console,
   and streams both over Wi-Fi (WCF2 protocol) to the viewer on your PC. It also answers
   discovery probes, so the viewer can confirm the console is there before connecting.
2. It proves the full grab → JPEG encode → network → viewer chain for both screens at one
   fixed, known-safe setting (top targeted at 20 fps, bottom at 5 fps, JPEG quality 70).
   It does **not** prove the final goal yet (a background system module that captures any
   screen, including HOME) — and the adaptive speed governor is not in this spike; the
   fixed setting is deliberate, so the fps in the log is the honest hardware number.

## Safety
1. SD card only. Nothing is installed, nothing touches NAND, FIRM, or system titles.
   There is no CIA in this package — the app is a `.3dsx` run from the Homebrew Launcher.
2. The package was machine-checked with `lanes/verifier/verify_package2.py`: **PASS**,
   zero violations, on both the package folder and the zip — every placed file is listed
   in PLACEMENT.txt, the delete-list below is complete, no placed path or file (including
   the binary's own strings) references any NAND/system location, and the runtime log is
   declared in REMOVAL.txt. Cross-check with the original `tools/verify_package.py`: **PASS**.
3. Worst case if it misbehaves: quit the app, delete the folder (see Removal). Done.

## Install (dev unit)
1. Extract `test-package-2-sd.zip` to the **root of the dev unit's SD card**.
   It creates exactly one folder: `/3ds/witnesscast-spike2-full/`
   (plus two small bookkeeping text files, PLACEMENT.txt and REMOVAL.txt, at the root).
2. Keep `pc/pc_viewer.py` on the PC — it does **not** go on the SD card.
   It needs Python 3 with Pillow (used to decode the JPEGs).
3. Put the SD card back in the dev unit and boot it normally.

## Run the test
1. Make sure the dev unit and your PC are on the **same Wi-Fi**.
2. On the dev unit, open the **Homebrew Launcher** and launch **witnesscast-spike2-full**.
   - Top screen: its own test pattern (colour bars).
   - Bottom screen: a different test pattern (stripes with a yellow border) — the two
     patterns are deliberately different, so a flipped or swapped screen is obvious.
3. Find the console's IP address: it is written in the app's log,
   `/3ds/witnesscast-spike2-full/spike2.log` on the SD card.
4. Discovery check (optional, on the PC):  `python3 pc_viewer.py --probe <console-ip>`
   - In this build `--probe` takes the console IP (a unicast probe) — it should print the
     console's stream port and protocol version 2. A bare `--probe` with no IP does not
     search the network in this build.
5. Manual / direct run (on the PC):  `python3 pc_viewer.py <console-ip>`
   A window should open showing **both screens stacked, live, as JPEG pictures**.
   The window title updates about once a second with the per-screen fps
   (top and bottom separately), a corrupt-frame count, and the frame counters.
   Targets are top 20 fps / bottom 5 fps — what the hardware actually achieves is
   part of what this test measures, so whatever you see is the answer, not a failure.
6. Press **START** on the console to quit the app cleanly.

## Send back
1. The file `/3ds/witnesscast-spike2-full/spike2.log` from the SD card (the app logs its
   own health there: boot, network state, every probe answered, per-frame encode size and
   encode time, per-second per-screen fps and drop totals, clean exit — it is the evidence
   even if the picture fails).
2. One line on what you saw: both pictures yes/no, roughly what fps the viewer title
   showed for top and bottom.

## Removal (complete)
Delete from the SD card:
- the folder `/3ds/witnesscast-spike2-full/` (the app **and** its runtime-created spike2.log)
- `/PLACEMENT.txt` and `/REMOVAL.txt` at the card root

Reboot. Nothing remains anywhere — nothing else was placed, and nothing was ever
written outside the SD card.
