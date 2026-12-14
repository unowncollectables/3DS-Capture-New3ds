# WitnessCast — SPIKE #2 FULL INTEGRATION (Lane 12)

One console app + one PC viewer that integrate all three partial Spike #2
lanes into the real WCF2 protocol. Everything lives in
`~/workspace/3ds-capture/spike2-full/`; no other tree was edited (encoder
and probe sources were **copied in**, not referenced in place).

## Safety / target (binding)
- **.3dsx only, no CIA, SD-card only, zero NAND access** — libctru
  userland only (gfx/soc/hid/apt), launched from the Homebrew Launcher.
- **Only hardware target: Nate's Mario-edition DEV UNIT. Red XL: never.**
- On the SD card this package places exactly:
  - `/3ds/witnesscast-spike2-full/witnesscast-spike2-full.3dsx`
  - `/3ds/witnesscast-spike2-full/spike2.log` (created at runtime)
- **Removal: delete the folder `/3ds/witnesscast-spike2-full/`. Done.**

## What was integrated
| Piece | Source lane | How it landed |
|---|---|---|
| Both-screen capture, both test patterns, per-screen counters | `spike2-bottom/` | `draw_top`/`draw_bottom` and the rotated-BGR8 framebuffer mapping copied into `source/main.c`; each screen keeps its own pattern and its own counter |
| Discovery responder | `spike2-disc/source/probe.c/.h` | Copied verbatim except the version constant: **`PROBE_PROTOCOL_VERSION` 1 → 2**; `probe_init(39734, 39733, 2, …)`, `probe_poll()` every loop iteration, `probe_close()` on exit. Probe = 9 B `WCFP?`+nonce, response = 12 B `WCFP!`+nonce echo+LE port+version 2, malformed silently ignored |
| JPEG encoder | `lanes/encoder-hosttest/encoder/jpeg_slice_encoder.c/.h` | Copied in; links **portlibs libjpeg-turbo 3.1.3** (`-ljpeg`, `LIBDIRS` += `$(PORTLIBS)`). Baseline, Huffman, **4:2:0** (wrapper default), force-baseline quality call, fixed 163,840 B staging buffer — overflow aborts the frame, never grows |
| Wire format | `lanes/design-protocol/PROTOCOL.md` (normative) | Implemented exactly: **32-byte header** (`WCF2`, version 2, header_len 32, screen_id 0/1, flags DROP_BEFORE/CONFIG_CHANGED, per-screen `frame_counter` consumed at capture-begin, slice_index 0, slice_count 8, quality, colour_format 0, width/height, payload_len, capture_tick_ms, **CRC-32** zlib-compatible over payload only). One complete baseline JPEG per frame per screen; no partial frames on the wire |
| Base app / log pattern | `spike/` | soc/TCP-listen skeleton and the flush-per-line SD self-test log, extended (below) |

**Console-side conversion (the WCF2 change vs the raw spikes):** the
framebuffers are rotated BGR8. For each 32-line slice (last slice 16
lines, 8 slices per 240-line frame) the app converts rotated BGR →
**upright RGB888** scanlines into the 38,400 B slice buffer and feeds
`jslice_feed()`, yielding (`svcSleepThread(0)`) between slices per
PROTOCOL §3.5. The wire image is therefore upright and correctly
coloured; the viewer does **no** rotation or channel swap.

## Send policy (deliberately simple — read this before judging fps)
- **Fixed rung R2** from the PROTOCOL §5.2 ladder for the whole session:
  **top 20 fps target (50 ms pacing), bottom 5 fps (200 ms), quality 70.**
  Top has strict scheduling priority; bottom is encoded only when no top
  frame was sent in that loop iteration. Pacing misses are skipped,
  never caught up in a burst.
- **Drop-don't-buffer:** there is no send queue or ring. One staging
  buffer, one frame in flight, encoded fully before any byte is sent.
  The client socket is `TCP_NODELAY` + non-blocking; every wait for
  writability in `send_all` is capped at **250 ms** (via `select()` —
  libctru headers have no `SO_SNDTIMEO`). A send that times out or
  errors drops the frame, closes the connection, and returns to
  `accept()` — the stream is never seconds behind live. Encode overflow
  / encode error likewise drops the frame (counter gap +
  `DROP_BEFORE` on the next sent frame for that screen).
- **The full adaptive governor (PROTOCOL §5.3–5.5: rung stepping,
  CPU/backlog signals, hysteresis, send ring) is the future
  sysmodule's job, not this spike's.** This spike proves the integrated
  pipeline at one known-safe rung; it does not claim governor behaviour.
- Encoding runs only while a viewer is connected (PROTOCOL §1.5);
  discovery answers whether or not a viewer is connected (§1.1/§6.1).
  One viewer at a time.

## Self-test log (extended)
`sdmc:/3ds/witnesscast-spike2-full/spike2.log`, flushed per line:
`BOOT` (now incl. `crc32_test=` — the §2.7 vector, expect `cbf43926`),
socInit/IP/listen lines, `PROBE discovery responder listening…` +
one `PROBE answered…` line per probe, `CLIENT CONNECT/DISCONNECT`,
one **`FRAME` line per sent frame** (`screen, counter, enc_bytes,
enc_ms, quality`), `DROP`/`SEND ERROR` lines with reasons, per-second
`TICK` (per-screen sent totals + fps, **last encoded size and encode ms
per screen**, per-screen drop totals, probes answered), and
`CLEAN EXIT` with all totals.

## PC viewer (`pc_viewer.py`)
WCF2 viewer: full §2.6 validation in order (header-rule failure =
desync → close; **CRC mismatch = discard + count corrupt, continue**;
JPEG decode failure likewise), per-screen counters/gap tracking,
discovery probe helper (`--probe <ip>`), live tkinter view of both
screens stacked. JPEG decode uses **Pillow 10.2.0** (verified present
on this machine) — permitted for this standalone viewer; it is not the
stdlib-only Witness viewer.

### Selftest — MEASURED on this machine (no console)
`python3 pc_viewer.py --selftest` — synthetic WCF2 server in-process
(Pillow-encoded q70 4:2:0 JPEGs of synthetic upright patterns) feeding
the viewer's **real** receive/validate/decode path, 10 top + 10 bottom
packets, with top counter 5's payload byte-flipped after its header CRC
was computed:
```
PASS selftest wcf2 packets=20 header_parse=ok packing_vector=ok crc_vector=ok crc_corrupt_dropped=1 (top counter 5, no crash, framing intact) counters_top=[0, 1, 2, 3, 4, 6, 7, 8, 9] counters_bottom=[0, 1, 2, 3, 4, 5, 6, 7, 8, 9] gap_top=1 spot_pixels=top(60,10)=yellow,top(10,10)=white,bottom(160,60)=pink,bottom(160,10)=purple,bottom(160,238)=yellow-border artifacts=/home/hatch/workspace/3ds-capture/spike2-full/build-out/selftest-top.ppm,/home/hatch/workspace/3ds-capture/spike2-full/build-out/selftest-bottom.ppm
```
Covered: header parse, the PROTOCOL §2.8 packing vector and §2.7 CRC
test vector (asserted byte-exact before the server starts), CRC
validation incl. the corrupted-payload case (dropped, counted, stream
continues, gap of exactly 1 in the top counter), both screens'
counters advancing, and spot-pixel colours on the decoded frames
(±14 tolerance for JPEG). Artifacts: `build-out/selftest-{top,bottom}.ppm`.
Not exercised headlessly: the tkinter display path (fed by the same
decoded RGB the selftest produced).

## Console build — MEASURED
```
export DEVKITPRO=/opt/devkitpro DEVKITARM=/opt/devkitpro/devkitARM
export PATH=/opt/devkitpro/devkitARM/bin:/opt/devkitpro/tools/bin:$PATH
cd ~/workspace/3ds-capture/spike2-full && make
python3 pc_viewer.py --selftest
```
Clean rebuild, **zero warnings** (log: `build-out/console-build.log`).
`WCF2`, `WCFP?`/`WCFP!`, and the `FRAME`/`PROBE` log strings verified
present in the built ELF.

- **`.3dsx` sha256: `59e8f601d848547589f9dc068cf7fc5c8f8d12bb88d1c85e4f2e069882c18dd3`**
  (copies at `spike2-full/witnesscast-spike2-full.3dsx` and `build-out/`;
  hashes in `build-out/SHA256SUMS`)

## What still needs Nate's dev-unit run
- **Everything on real hardware is unproven**: on-console JPEG encode
  cost (read `enc_ms` in `spike2.log` — host numbers say nothing about
  the ARM11), real achieved fps at R2 over Wi-Fi, whether the bottom
  framebuffer's rotated layout matches the top's assumption, discovery
  answering under libctru on the real LAN, and clean START exit.
- A flip/colour error on either screen would be visible immediately
  from the two distinct patterns; the fix would be in the slice
  converter's mapping in `source/main.c`.
- Run steps: copy `build-out/witnesscast-spike2-full.3dsx` to SD
  `/3ds/witnesscast-spike2-full/`, launch from Homebrew Launcher on the
  **dev unit**, then on the PC (same Wi-Fi):
  `python3 pc_viewer.py --probe <console-ip>` (IP is in `spike2.log`)
  and `python3 pc_viewer.py <console-ip>`. Press START to exit; return
  `spike2.log` with the verdict.

## Files in this tree
- `source/main.c` — integrated console app
- `source/jpeg_slice_encoder.c/.h` — copied from the encoder lane
- `source/probe.c/.h` — copied from spike2-disc (version byte → 2)
- `Makefile` — spike2-bottom's, retargeted, `-ljpeg` + portlibs added
- `pc_viewer.py` — WCF2 viewer with `--selftest` / `--probe`
- `build-out/` — `.3dsx`, build log, selftest output + PPMs, SHA256SUMS
- `SPIKE2-FULL.md` — this file
