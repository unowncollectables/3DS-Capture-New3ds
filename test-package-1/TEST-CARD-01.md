# TEST PACKAGE #1 — WitnessCast Spike (homebrew frame-grab + stream proof)

**TARGET: the Mario-edition DEV UNIT only. Do NOT run this on the red launch-day XL.**
The red unit gets this project only after it is proven on the dev unit (graduation rule).

## What this test proves — and what it doesn't
This is a homebrew app that draws a test pattern on its own top screen, grabs that
framebuffer, and streams it over Wi-Fi to a small viewer on your PC. It proves the
grab → network → viewer chain end to end. It does **not** prove the final goal yet
(a background system module that captures any screen, including HOME) — that is
Phase 1 in DESIGN.md. Everything downstream of the capture hook (viewer, discovery,
protocol) has already been proven on PC against a simulator.

## Safety
- SD card only. Nothing is installed, nothing touches NAND, FIRM, or system titles.
- The package was machine-checked with `tools/verify_package.py`: **PASS** —
  every placed file is listed in PLACEMENT.txt, the delete-list below is complete,
  and no placed path or file references any NAND/system location.
- Worst case if it misbehaves: quit the app, delete the folder (see Removal). Done.

## Install (dev unit)
1. Extract `test-package-1-sd.zip` to the **root of the dev unit's SD card**.
   It creates exactly one folder: `/3ds/witnesscast-spike/`
   (plus two small bookkeeping text files, PLACEMENT.txt and REMOVAL.txt, at the root).
2. Put the SD card back in the dev unit and boot it normally.

## Run the test
1. Make sure the dev unit and your PC are on the **same Wi-Fi**.
2. On the PC, keep `pc/pc_viewer.py` handy (Python 3, nothing to install).
3. On the dev unit, open the **Homebrew Launcher** and launch **witnesscast-spike**.
   - Top screen: colour bars, a sweeping white bar, a bouncing orange box.
   - Bottom screen: status text, including the console's IP address.
4. On the PC, run:  `python3 pc_viewer.py --probe`
   (or `python3 pc_viewer.py <the IP shown on the bottom screen>` if probing misses it).
   A window should open showing the same animated pattern, live. The window title
   shows the received fps — expect single digits to low teens (raw frames are big;
   this spike is about proof, not speed).
5. Press **START** on the console to quit the app cleanly.

## Send back
- The file `/3ds/witnesscast-spike/spike.log` from the SD card (the app logs its own
  health there: boot, network state, per-second frame counts, clean exit — it is the
  evidence even if the picture fails).
- One line on what you saw: picture yes/no, roughly what fps the viewer showed.

## Removal (complete)
Delete from the SD card:
- the folder `/3ds/witnesscast-spike/` (the app **and** its spike.log)
- `/PLACEMENT.txt` and `/REMOVAL.txt` at the card root

Reboot. Nothing remains anywhere — nothing was ever written outside the SD card.
