# WitnessCast — SPIKE #2: Bottom Screen

Extends Spike #1 (top screen only) to stream **both** screens. Everything
here lives in `~/workspace/3ds-capture/spike2-bottom/` (a copy of `spike/`);
the original spike tree was not touched.

## Safety / target (binding, unchanged from Spike #1)
- **SD-card only, zero NAND access.** Ships as a **.3dsx only** — no CIA was
  built. The app uses only libctru gfx/soc/hid/apt in userland, launched
  from the Homebrew Launcher.
- **Only hardware target: Nate's Mario-edition DEV UNIT.** Never the red XL.
- On the SD card this package places exactly:
  - `/3ds/witnesscast-spike2-bottom/witnesscast-spike2-bottom.3dsx`
  - `/3ds/witnesscast-spike2-bottom/spike2.log` (created at runtime by the app)
- **Removal: delete the folder `/3ds/witnesscast-spike2-bottom/`. Done.**

## Format extension spec — WCF2
Minimal extension of WCF1: the **20-byte little-endian header is byte-for-byte
the same layout**, the magic stays `WCF1`, the port stays **TCP 39733**, one
client at a time. The header's `format` field becomes the screen/format code,
and frames **alternate** TOP, BOTTOM, TOP, … on the single connection.
The app starts on TOP at boot; the alternation phase then simply persists
for the life of the process (a reconnecting client joins mid-alternation —
receivers must dispatch on `format`, never on frame position parity):

| format | screen | width × height | payload_len | layout |
|---|---|---|---|---|
| 1 | TOP (`GFX_TOP`, left) | 400 × 240 | 288,000 | BGR8-rotated — **identical to Spike #1 WCF1** |
| 2 | BOTTOM (`GFX_BOTTOM`) | 320 × 240 | 230,400 | BGR8-rotated, same rotation mapping |

Header: `char[4] magic "WCF1"; u32 width; u32 height; u32 format; u32 payload_len`,
then the raw payload. Rotation mapping (both screens, inverse in the viewer):
screen pixel (x, y) is at payload offset `((x*240) + (239-y)) * 3`, bytes `[B,G,R]`
— the height term is 240 for both screens, only the width differs.

Consequences:
- A receiver dispatches purely on `format` (the viewer additionally validates
  that width/height/payload_len match the format's screen spec and rejects
  anything else).
- A Spike #1 top-only stream is a valid WCF2 stream that simply never sends
  format=2 — which is what makes the cross-check below pass.
- Cost: each screen is sent every other loop iteration, so per-screen stream
  fps is half the send rate; combined wire rate is unchanged in shape
  (288,000 + 230,400 = 518,400 B per top+bottom pair, + 2×20 B headers).
  At ~1 MB/s effective Wi-Fi that's ~1.9 pairs/s; at ~2 MB/s ~3.9 pairs/s.
  Still a proof-of-pipeline raw format, same caveat as Spike #1.

## Console app changes (`source/main.c`)
- `gfxInitDefault()` (BGR8 on **both** screens), then both framebuffers are
  fetched every loop: `gfxGetFramebuffer(GFX_TOP, GFX_LEFT, …)` and
  `gfxGetFramebuffer(GFX_BOTTOM, GFX_LEFT, …)`.
- **Bottom pattern (unmistakable vs top):** 6 *horizontal* stripes in a
  different palette (purple/pink/blue/green/lime/orange), a *horizontal*
  sweeping white bar, a bouncing *cyan* box, a yellow border, and its **own**
  16-bit binary counter (magenta set / dark navy clear; blocks 14×14 at
  x=8+i·19, y=218 — tighter pitch because 320 px can't fit the top's layout).
- **Top pattern:** unchanged from Spike #1 (vertical bars, vertical sweep,
  orange box, green counter, blocks 16×16 at x=10+i·22, y=215).
- Each screen's counter carries **that screen's own stream sequence number**:
  it shows the seq its next streamed frame will carry and increments only
  when that screen is actually sent, so a viewer decoding counters sees
  exactly +1 per received frame of that screen despite the alternation.
- **No more bottom text console:** `consoleInit(GFX_BOTTOM)` is gone — the
  bottom framebuffer is a picture now. The console IP is in `spike2.log`,
  and the viewer finds the console with `--probe`. START still exits cleanly.
- **Self-test log extended** (`sdmc:/3ds/witnesscast-spike2-bottom/spike2.log`,
  flushed per line as before): BOOT line now records both screens' dims/fmt/
  payload; the per-second `TICK` line now carries per-screen stats —
  `top_sent_total`, `bottom_sent_total`, `fps_sent_top`, `fps_sent_bottom` —
  plus loop fps and client status; send errors name the screen that failed
  (`SEND ERROR screen=top|bottom`); `CLEAN EXIT` reports both totals.

## PC viewer changes (`pc_viewer.py`)
- `read_frame()` validates each frame against its format code's screen spec.
- `view()` shows **both screens stacked** (top ×2 over bottom ×2, each in its
  own label, updated as its frames arrive); the window title reports
  per-screen received fps.
- `--probe` unchanged. `--selftest` extended to both screens (below).
- Artifacts: `build-out/selftest-top.ppm`, `build-out/selftest-bottom.ppm`,
  plus `build-out/selftest-frame.ppm` (top, Spike #1 name kept).

## What was proven (PC-side, measured on this machine, no console)
1. **Build:** devkitARM (arm-none-eabi-gcc 16.1.0, `/opt/devkitpro`) —
   `make` in `spike2-bottom/` → `witnesscast-spike2-bottom.3dsx` built clean.
   - sha256: `f332cb587f68ff58ba8ac796cb4d8a964645f9798d0fc5036cec32c0dee7b641`
   - Full hashes: `build-out/SHA256SUMS`.
2. **Viewer selftest (both screens)** — `python3 pc_viewer.py --selftest`
   (synthetic WCF2 server on localhost serving 15 alternating pairs through
   the viewer's real receive/validate/convert path; verifies alternation
   order, per-screen dims/fmt/payload, per-screen counters 0..14 advancing
   by exactly 1, and spot pixels of each screen's distinct pattern):
   ```
   PASS selftest frames=30 top=15x(400x240 fmt=1 payload=288000) bottom=15x(320x240 fmt=2 payload=230400) alternation=top,bottom counters_top=0..14 counters_bottom=0..14 advancing_by=1 top_crc32=db030afb bottom_crc32=c8bfde43 artifacts=/home/hatch/workspace/3ds-capture/spike2-bottom/build-out/selftest-top.ppm,/home/hatch/workspace/3ds-capture/spike2-bottom/build-out/selftest-bottom.ppm
   ```
   Spot pixels verified on the converted upright RGB: top (60,10)=yellow
   (255,255,0); bottom (160,60)=pink (255,0,128); bottom (2,120)=yellow
   border (255,255,0).
3. **Cross-check vs `tools/console_simulator.py`:** the format **stays
   compatible for the top screen** — top frames are unchanged WCF1, so the
   unmodified simulator's top-only stream was read by the new viewer code
   (`read_frame` + counter decode + RGB conversion), 6 frames:
   ```
   PASS compat console_simulator -> spike2 viewer: frames=6 dims=400x240 fmt=1 payload=288000 counters=[0, 1, 2, 3, 4, 5] advancing_by=1
   ```
   (The reverse direction — Spike #1's viewer reading a WCF2 stream — is
   *not* compatible: the old viewer asserts nothing but would try to draw
   320×240 bottom frames into its 400×240 window. Use the new viewer for
   Spike #2; that's expected and why the format field now carries the
   screen code.)

Not exercised headlessly: the tkinter display path itself (same PPM bytes
the selftest produced feed it, as in Spike #1).

## What still needs Nate's dev-unit run
- Hardware proof of the **bottom framebuffer grab + rotation on real
  hardware**: that `GFX_BOTTOM` BGR8 has the same rotated layout as the top
  (assumed, coded, PC-verified against synthetic frames — only hardware
  confirms it). A flip on either screen is a one-line fix in both mappings;
  the two patterns + independent counters make any mix-up/flip obvious.
- That both patterns are visible on the console's own screens while streaming,
  real per-screen fps over Wi-Fi (read `fps_sent_top`/`fps_sent_bottom` in
  `spike2.log`), and clean START exit with the extended log lines.
- Run steps: copy `build-out/witnesscast-spike2-bottom.3dsx` to
  SD `/3ds/witnesscast-spike2-bottom/`, launch from Homebrew Launcher on the
  **dev unit**, then on the PC (same Wi-Fi): `python3 pc_viewer.py --probe`
  or `python3 pc_viewer.py <console-ip>` (IP is in `spike2.log`). Press
  START to exit; return `spike2.log` with the verdict.

## Build commands (as used)
```
export DEVKITPRO=/opt/devkitpro DEVKITARM=/opt/devkitpro/devkitARM
export PATH=/opt/devkitpro/devkitARM/bin:/opt/devkitpro/tools/bin:$PATH
cd ~/workspace/3ds-capture/spike2-bottom && make
python3 pc_viewer.py --selftest
```
