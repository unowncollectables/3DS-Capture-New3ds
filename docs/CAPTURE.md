# CAPTURE.md — real framebuffer capture, sleep pause, core placement

Review pass 2 (2026-12-13). **Nothing here has run on a console yet.**
Every feature below is OFF unless `sdmc:/3ds-capture/config.txt` turns
it on; with no new keys the module streams the synthetic test pattern
exactly as before, and the default `3dscapture.cxi` exheader is
unchanged.

## 1. How capture works on a 3DS (what the research found)

**Where the picture is.** The GPU's display controller (PDC) scans two
framebuffers per screen out to the LCDs. Its registers say which buffer
is live and how it is laid out:

| PA | Register (top) | PA | Register (bottom) |
|---|---|---|---|
| 0x10400468 / 0x1040046C | left-eye buffer A / B | 0x10400568 / 0x1040056C | buffer A / B |
| 0x10400494 / 0x10400498 | right-eye buffer A / B | — | — |
| 0x10400470 | format (bits 0-2 pixel format, bit 5 = 3D, bit 6 = normal 2D) | 0x10400570 | format |
| 0x10400478 | select (bit 0: A or B is live) | 0x10400578 | select |
| 0x10400490 | stride (bytes between stored rows) | 0x10400590 | stride |

These are the same registers Luma3DS's Rosalina reads for its
screenshots (`sysmodules/rosalina/include/draw.h`), read here from
public source for reference only. One difference: Rosalina picks A/B
for both screens from the *bottom* select register; we use each
screen's own select by default and offer `fb_select=bottom` to match
Rosalina if the top screen tears or shows the wrong buffer.

**Layout.** Buffers are stored rotated — the LCDs scan along the short
side — so each stored row is one display column of 240 pixels, and
display pixel (x, y) is at `base + x*stride + (239-y)*bpp`. Top-screen
modes: 3D (separate left/right buffers, 400 rows each), normal 2D (400
rows), and the 800-row "wide" 2D mode (we box-average it 2:1 back to
400 so the encoder always sees 400x240).

**Formats** (low 3 bits; little-endian memory layout):
0 RGBA8 (A,B,G,R in memory), 1 BGR8 (B,G,R), 2 RGB565, 3 RGB5A1,
4 RGBA4. Sub-8-bit channels expand by bit replication. (The pre-built
`docs/branches/shared/capture_real.inc` gets RGBA8 and BGR8 wrong — red
and blue swapped, RGBA8 off by a byte; `module-stream/source/fbconv.c`
supersedes it.)

**How a separate process can read them.** Three ways, all read-only:

- **bit31** — Luma3DS's kernel extension maps physical memory at
  `VA = PA | 0x80000000` in every process (the same window NTR 3.6.1
  copies framebuffers through). The registers and the pixels are both
  read through it. Needs Luma (detected first with
  `svcGetSystemInfo(0x10000, 0)`; we never touch the window
  otherwise). No exheader grant.
- **vram** — registers via bit31, pixels through a read-only static
  mapping of VRAM at 0x1F000000 that the exheader can request
  (`MemoryMapping: 0x1F000000 - 0x1F5FFFFF:r`, the line probe2's
  mapping CXI already carries). Only works for framebuffers in VRAM
  (the HOME Menu's bottom screen is; retail games vary; libctru
  homebrew usually uses FCRAM). Needs the **-ext** CXI.
- **gsp** — ask `gsp::Gpu` with `ImportDisplayCaptureInfo` (command
  0x0018; no GPU right is ever taken, so the game is never blocked).
  It returns the displayed left/right buffer VAs, format and stride;
  pixels then come through the VRAM window or bit31. Needs the -ext CXI.

Paths deliberately *not* used: taking the GPU right / GX DisplayTransfer
(a single-owner blocking lock that can stall the game and HOME — see
`docs/branches/gx-transfer/BRIEF.md`), Rosalina's kernel backdoor
(`svcCustomBackdoor`), and inter-process DMA.

## 2. What the module does with it

- `source/fbsrc_3ds.c` finds the live buffer per method and checks it
  before any pixel read: known format, sane stride, rows matching the
  mode, address 8-aligned and the *whole frame* inside VRAM or inside
  the console's real FCRAM size.
- `source/fbconv.c` (portable, host-tested) converts one slice at a
  time to upright RGB888, at full or half res, reading each stored-row
  span with 32-bit loads (the bit-31 window also covers IO registers,
  so it may be uncached; fewer, wider reads matter there).
- `source/capture.c` latches the screen's buffer once per frame (slice
  0) and keeps it for the frame's other slices. **Any failure makes that
  frame the test pattern; the next frame retries.** So you always get
  a picture, and "fb never worked" shows up as the pattern in the
  viewer plus `CAPTURE ... state=FALLBACK reason=...` in capture.log.

Log lines (new, all parsed by `tools/parse_capture_log.py`):

```
3DSCAP CAPTURE init source=fb requested=auto method=bit31 luma=yes vram_window=no gsp=n/a select=own fcram_mb=256 result=ok eye=left
3DSCAP CAPTURE screen=top state=LIVE pa=0x18300000 fmt=0x042 stride=720 rows=400 eye=left
3DSCAP CAPTURE screen=top state=FALLBACK reason=addr-range fb_frames=812
3DSCAP FB top phys=0x18300000 bottom phys=0x1848F000 result=ADDR_OK code=0x00000000
3DSCAP SELFTEST result=PASS reason=fb-capture        (or DEGRADED reason=fb-fallback-pattern)
3DSCAP SLEEP state=paused reason=lid-closed / state=resumed paused_ms=N
3DSCAP CORE thread=encode requested=1 prio=0x3F result=OK   (or FAILED fallback=default)
3DSCAP STATS ... peak1s_pct=N fb_frames=N pattern_frames=N paused=0|1
```

Known limits: a frame is read slice by slice *while* it is being
encoded, so a game that flips buffers mid-encode can show tearing (a
whole-frame snapshot needs up to 384 KB the memory budget does not
have). Capture is the left eye unless `capture_eye=right`; streaming
both eyes needs a protocol change. Whether the bit-31 window is cached
(stale or ghosted frames) is a hardware question.

## 3. Sleep / lid pause (`sleep_pause=on`)

The module is RunnableOnSleep, so it would keep encoding with the lid
shut. The proper PTM sleep notifications (0x101 sleep requested,
0x104 going to sleep, ...) oblige every subscriber to reply/ack through
`ptm:sysm`, or sleep is held up — too risky for a module that must
never get in the system's way. Instead a 4 KB-stack thread polls the
read-only `ptm:u` GetShellState every 250 ms: lid shut -> no new
frames start; lid open -> pacing restarts cleanly (no catch-up burst).
Needs `ptm:u`, i.e. the -ext CXI; on the default CXI it logs
`SLEEP watch=off reason=ptm-unavailable` and does nothing.

## 4. Core placement (`encode_core=N`)

Every module thread runs on core 0 (the application core, shared with
the game) because the exheader says IdealProcessor 0, AffinityMask 1.
makerom only accepts AffinityMask 0-3 (cores 0/1) and IdealProcessor
0-1; New 3DS core 2 is gated by a separate kernel flag,
`CanAccessCore2`.

The -ext CXI sets AffinityMask 3 and CanAccessCore2 but keeps
IdealProcessor 0, so every thread created with the default core still
lands on core 0 exactly as before. `encode_core=1` then creates only
the encode thread on core 1 (the system core) at priority 0x3F, the
lowest, so system services always win; `encode_core=2` asks for New
3DS core 2. If the kernel refuses (default CXI, Old 3DS, or core 2 not
available to a sysmodule), the log says `CORE ... result=FAILED
fallback=default` and the thread is created on the default core.
Caveat: on core 1 the encoder runs only when the system core is idle,
so wall-clock encode times (and the governor's cpu_frac) can rise; the
governor then lowers the rate, which is the safe direction.

## 4a. Tearing: `fb_snapshot=on` (default off)

A frame is encoded slice by slice over several milliseconds while the
game may flip buffers (or redraw the one we latched), so a frame can
mix two pictures. The STATS line now ends with `fb_flips_mid=N`:
frames whose displayed buffer changed between the latch and the end of
the read (a likely tear). `fb_snapshot=on` converts the whole frame
in one burst at slice 0 and serves the slices from that copy, shrinking
the tear window from the encode time to the burst. Only HALF-RES frames
are snapshotted: a full-res copy (288,000 B) does not fit the module's
1,572,864 B ceiling (headroom 163,528 B before this); the half-res
buffer is 72,000 B of heap, allocated on first use only when the toggle
is on (no memory -> `CAPTURE snapshot=off reason=no-memory`, and the
frame is read as before). Full-res frames log
`CAPTURE snapshot=half-only` once and are read as before. Pair it with
`ladder_variant=halfres_a` (config-examples/14).

## 4b. Caches: `fb_cache=flush` (default off, -ext CXI)

The static VRAM mapping is a cached mapping (Rosalina's own source
marks its VRAM pointer "cached"), and the New 3DS has a 2 MB L2, so the
`vram`/`gsp` paths could return lines of an older frame (ghosting).
`fb_cache=flush` calls svcFlushProcessDataCache over the latched frame
before reading it. It is a clean+invalidate, never an invalidate-only:
an invalidate could throw away dirty lines that game code on another
core wrote to the same memory. The SVC is granted only by
stream-ext.rsf, so the module calls it only when it has detected the
-ext VRAM window (the two grants come from the same RSF, enforced by
check_rsf_diff.py); on the default CXI it logs
`CAPTURE cache=off reason=needs-ext-cxi` and never makes the call
(an ungranted SVC would kill the module). If the kernel refuses the
range (e.g. the bit-31 window, which the kernel does not track), it
logs `cache=off reason=refused` once and reads as before.

## 4c. Review pass 3 sweep (what changed and why)

- Register snapshot: the five PDC registers are separate reads; a mode
  switch between them could pair one mode's address with another's
  format/stride. Now two identical snapshots are required (3 tries),
  else that frame is the pattern with `reason=reg-unstable`.
- FCRAM bound: the region sum can be smaller than physical RAM (an
  old-model title's layout on New 3DS) and wrongly rejected real
  buffers as `addr-range`; with Luma the bound is raised to the real
  size (Luma GetSystemInfo 0x10000/0x201 = New 3DS -> 256 MB, else
  128 MB). Reads stay inside physical FCRAM either way.
- Shutdown: the fb session was closed while the encode thread could
  still be mid-read. The encode thread now exits on shutdown; main
  wakes and joins it (300 ms) and only then closes the session; if it
  does not stop, the handle is left to process exit
  (`CAPTURE shutdown=deferred reason=encoder-busy`).
- Log cap: after 40 transitions the log went silent forever; it now
  adds a `CAPTURE suppressed=N ...` summary every 1000 transitions.
- Checked and left alone: bit-31 window bounds (VA = PA | 0x80000000
  stays below 0xB0000000 for every accepted PA); stride/format/wide
  checks (fbconv_check runs before every pointer is formed, overflow
  included); a mid-stream format change (each frame re-latches and
  keeps one latch, so a change lands on a frame boundary; a buffer
  freed mid-frame is still mapped physical memory, read only); sleep
  pause (no new frame starts while paused; the one in flight finishes
  or aborts). Known limitation: with `encode_core=1` the encoder holds
  the ring/stats locks briefly on a core where system threads can
  pre-empt it, so the network thread can wait on it; shutdown does not
  depend on it (STREAM_END is sent without the ring lock).

## 5. Which CXI

`module-stream/build.sh` builds two files from the same ELF, both
program ID 00040130000caa02:

- `3dscapture.cxi` — default exheader (srv:, fs:USER, soc:U; core 0).
  Supports `capture_source=fb` with `fb_method=bit31`/`auto` only.
- `3dscapture-ext.cxi` — `stream-ext.rsf`: + gsp::Gpu, + ptm:u, +
  read-only VRAM mapping, + FlushProcessDataCache, AffinityMask 3,
  CanAccessCore2. Needed for
  `fb_method=vram|gsp`, `sleep_pause=on` and `encode_core=1|2`.

Copy exactly one of them to `/luma/sysmodules/00040130000CAA02.cxi`.
`check_rsf_diff.py` (run by build.sh and `make test`) fails if
stream-ext.rsf ever differs from stream.rsf by more than those lines.
The -ext CXI has not been through the §0 audit; it is for Nate's own
console.

## Hardware round 1 (2026-12-14): freeze on leaving the Homebrew Launcher

First real-hardware run (New 3DS, Luma, Rosalina 2.4.3, step 10
config): real capture worked (top RGB565 then 3D BGR8, ~10 fps), then
the console hard-froze (no exception screen) when the Homebrew
Launcher exited to the HOME Menu. The log ended on a normal STATS line.

What a freeze with no exception screen points at: an ARM11 bus stall
(touching GPU registers while the GPU is held in reset, or reading a
physical address nothing answers), not a data abort. Changes:

- Always on (they only skip or delay reads):
  - `fbconv_validate()`: zero / all-ones registers, bad format, stride,
    alignment, and `stride*rows` wholly inside VRAM or FCRAM, before the
    pixel pointer exists.
  - Backoff: a failed latch means no register or pixel access on that
    screen for 250 ms, doubling to 2 s.
  - Settle: a format/stride change (app exit, HOME Menu, 2D/3D) waits
    300 ms and must still be there before pixels are read.
  - Per-slice revalidation of the format/stride registers; a change
    abandons the rest of the frame.
  - `3DSCAP CAPTURE change ...` lines (one per screen per second, with a
    suppressed count) and a 100 ms log flush, so the next freeze leaves
    a trail.
- Off by default: `fb_gpu_guard=on` (read PDN_GPU_CNT, PA 0x10141200, and
  skip while bit 0 says the GPU is in reset), `encode_prio=low`
  (encoder at 0x3E, below the game). Config example 15 turns both on.
