# WitnessCast — SPIKE #1 Notes

## Safety / target (binding, Nate Dec 11, 2026)
- **SD-card only, zero NAND writes.** This spike ships as a **.3dsx only**. No .cia
  was built or shipped (makerom/bannertool are also absent from this machine —
  checked `/opt/devkitpro` — but a CIA would not have been shipped regardless:
  installing one writes title data via the system installer).
- **First and only hardware target for Test Package #1: Nate's Mario-edition
  DEV UNIT (dual IPS).** Never first on his red launch-day New 3DS XL daily driver.
- **Graduation rule:** the red XL only ever receives (a) well-tested, proven
  things or (b) multiplayer-test-related stuff — nothing experimental, ever.
  Packaging anything for the red XL is out of scope until this streamer is
  proven on the dev unit.
- The app itself makes no NAND/FIRM/ctrnand access: it uses only libctru
  gfx/soc/hid/apt in userland, launched from the Homebrew Launcher.

## Complete file list placed by Test Package #1
On the SD card (the ONLY change to the console/card):
- `/3ds/witnesscast-spike/witnesscast-spike.3dsx`  (SMDH metadata is embedded in the .3dsx)
- `/3ds/witnesscast-spike/spike.log`  (created at runtime by the app itself — see Self-test log below; same folder, deleted with it)

On the PC: `pc_viewer.py` (single file, Python 3 standard library only) — run from anywhere, writes nothing unless `--selftest` is used (then it writes `build-out/selftest-frame.ppm` next to the spike sources on the PC, not on the console).

**Removal: delete the folder `/3ds/witnesscast-spike/` from the SD card. Done.**
Nothing else on the card or console changes; no save data, no settings, no NAND state.

## Self-test log (Amendment 3, Nate Dec 11, 2026)
The app writes a health log to **`sdmc:/3ds/witnesscast-spike/spike.log`** — a
plain SD file inside the app's own folder, fully inside the safety terms above
(no NAND; deleted when the folder is deleted). Every line is timestamped with
elapsed seconds and frame count, and flushed immediately, so even a crash
leaves the evidence written so far. Lines logged:
- `BOOT ...` (protocol/port/format/payload size) and `socInit result=...`
- `IP <address>` once the console's own IP is known
- `TCP server listening on 39733 ...` (with bind/listen results)
- `CLIENT CONNECT from <ip>` and `CLIENT DISCONNECT / SEND ERROR errno=...`
- One `TICK` line per second: total frames, total frames sent, loop fps,
  sent fps, client status — plus any send error as it happens
- `CLEAN EXIT via START ...` when START quits normally

Purpose: even if the picture fails on hardware, Nate returns this one file and
it shows exactly which link broke (Wi-Fi/socInit, listen, connect, send, or
the viewer side). If `spike.log` itself is missing after a run, that points at
the SD path/launch itself.

Protocol note: the WCF1 protocol is unchanged by this amendment (magic
`WCF1`, 20-byte header + raw payload, TCP 39733), so the PC viewer, its
`--selftest`, and the separate lane's console simulator / package verifier
all interoperate against the same spec.

## What the spike proves
- **Grab path:** the app draws an animated test pattern (8 colour bars, a sweeping
  white bar, a bouncing orange box, a 16-bit binary frame counter along the bottom)
  directly into the TOP screen framebuffer obtained with
  `gfxGetFramebuffer(GFX_TOP, GFX_LEFT, ...)` after `gfxInitDefault()`, then sends
  that same framebuffer memory over Wi-Fi. (This proves grab+transport+viewer for
  its own screen; a future sysmodule grabbing *other* titles is separate work.)
- **Framebuffer format / rotation:** default libctru format **BGR8** (3 bytes/px).
  The 3DS top framebuffer is stored rotated: screen pixel (x: 0–399 left→right,
  y: 0–239 top→bottom) lives at byte offset `((x*240) + (239-y)) * 3`, bytes
  `[B,G,R]`. The app's `px()` writes with that mapping; the viewer's
  `payload_to_rgb()` inverts exactly it, so the PC picture should be upright with
  correct colours. If Nate's hardware run shows a flip, it is a one-line fix in
  both mappings — the bars/sweep/box/counter make any flip immediately obvious.
- **Transport:** TCP server on the console, **port 39733**, one client at a time;
  on disconnect it returns to `accept()`. Wire format `WCF1`: 20-byte little-endian
  header (magic `WCF1`, width=400, height=240, format=1 = BGR8-rotated,
  payload_len=288000) followed by the raw 288,000-byte payload.
- **Console UI:** bottom screen is a text console (title, IP via `gethostid()`,
  frame count, ~fps updated every second, client status). Exit with START;
  sockets close, then `socExit()`/`gfxExit()`.
- **PC viewer:** `pc_viewer.py <console-ip>` (tkinter, live frames scaled ×2
  nearest-neighbour via in-memory P6 PPM → `PhotoImage`, received fps in the
  window title); `--probe` unicast-probes the local /24 on port 39733 with
  threaded short-timeout connects; `--selftest` needs no console (see below).

## Viewer selftest — MEASURED on this machine (no console)
Command: `python3 pc_viewer.py --selftest` (synthetic WCF1 server on localhost
serving 30 frames; viewer code path receives, validates, converts them).
Result:
```
PASS selftest frames=30 dims=400x240 fmt=1 payload=288000 rgb_checksum_crc32=b2d381ed
```
Artifact: `build-out/selftest-frame.ppm` (P6, 400×240, 288,000 pixel bytes).
Spot-checked pixels match the expected bars: (10,10)=white (255,255,255),
(60,10)=yellow (255,255,0), (110,10)=cyan (0,255,255). So the PC half —
protocol parsing, rotation/colour conversion, PPM generation — is verified
end-to-end. The tkinter display path itself was not exercised headlessly;
it uses the same PPM bytes the selftest produced.

## Frame / fps arithmetic
- One raw frame: 400 × 240 × 3 B = **288,000 bytes** (+ 20-byte header).
- At ~1 MB/s effective Wi-Fi throughput: ~3.4 fps. At ~2 MB/s: ~6.9 fps.
  Raw BGR8 is therefore a proof-of-pipeline format, not a watchable stream —
  compression (JPEG exists in portlibs as `libjpeg.a`, deliberately NOT wired
  in this spike; raw had to work first) is the obvious next step after the
  hardware proof.

## What this does NOT prove
- No sysmodule, no capturing of other titles or the HOME menu, no bottom-screen
  streaming, no audio, no compression, no Azahar testing (Azahar cannot host
  the eventual sysmodule, and this .3dsx's hardware behaviour — including the
  exact on-console orientation — is only proven by Nate's dev-unit run).

## Build
Toolchain found on this machine:
- devkitPro at `/opt/devkitpro`, devkitARM **arm-none-eabi-gcc 16.1.0**,
  libctru present, `3dsxtool`/`smdhtool` present in `/opt/devkitpro/tools/bin`.
- **makerom and bannertool: NOT present** (and not needed — .3dsx only, see Safety).
- Python 3.12.3 for the viewer.

Build commands used:
```
export DEVKITPRO=/opt/devkitpro DEVKITARM=/opt/devkitpro/devkitARM
export PATH=/opt/devkitpro/devkitARM/bin:/opt/devkitpro/tools/bin:$PATH
cd ~/workspace/3ds-capture/spike && make
python3 pc_viewer.py --selftest
```

## Run it (dev unit)
1. Copy `build-out/witnesscast-spike.3dsx` to SD: `/3ds/witnesscast-spike/witnesscast-spike.3dsx`
2. Boot the dev unit, open Homebrew Launcher, launch **WitnessCast Spike**.
   Bottom screen shows the console IP once Wi-Fi is up.
3. On the PC (same Wi-Fi): `python3 pc_viewer.py <that IP>` — or `python3 pc_viewer.py --probe`.
4. Press START on the console to exit cleanly.
5. Afterwards, `spike.log` sits next to the .3dsx in `/3ds/witnesscast-spike/` — send that file back with any verdict, good or bad.

## Outputs (`build-out/`, hashes in `build-out/SHA256SUMS`)
- `witnesscast-spike.3dsx` — sha256 `736355ce977dde031489ea80030fdac93c178e39d32a8a89352d88dc3885ad08` (rebuilt with the Amendment 3 self-test log; supersedes the earlier hash)
- `pc_viewer.py`, `selftest-frame.ppm`, `SHA256SUMS`
