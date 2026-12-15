# config-examples — ready-made `sdmc:/3ds-capture/config.txt` files

Copy ONE of these to the SD card as `/3ds-capture/config.txt` (the
module reads only that name). Lines starting with `#` are comments.
Every key not listed keeps its default, and with no config file at all
the module streams the synthetic test pattern exactly as before.

| File | CXI to use | What it tests |
|---|---|---|
| `00-default.txt` | either | known-safe baseline (pattern) |
| `10-fb-bit31.txt` | `3dscapture.cxi` | real screens via Luma's bit-31 window |
| `11-fb-bit31-both-screens.txt` | `3dscapture.cxi` | real screens, top + bottom |
| `12-fb-bit31-right-eye.txt` | `3dscapture.cxi` | 3D right eye on the top screen |
| `13-fb-bit31-rosalina-select.txt` | `3dscapture.cxi` | only if 12/10 tear or show the wrong buffer |
| `14-fb-bit31-snapshot.txt` | `3dscapture.cxi` | tearing A/B: half-res frames read in one burst (`fb_snapshot=on`) |
| `15-fb-bit31-hardened.txt` | `3dscapture.cxi` | freeze hunt: GPU power guard + low encoder priority, then exit an app to HOME |
| `16-fb-bit31-fast.txt` | `3dscapture.cxi` | speed A/B: fast DCT, burst reads, encoder reuse, 40 % CPU budget |
| `17-fb-bit31-poll-relax.txt` | `3dscapture.cxi` | freeze A/B: capture/network threads below the game, slower polling |
| `18-fb-bit31-no-heartbeat.txt` | `3dscapture.cxi` | freeze A/B: no heartbeat SD writes |
| `20-ext-fb-vram.txt` | `3dscapture-ext.cxi` | pixels through the read-only VRAM window |
| `21-ext-fb-gsp.txt` | `3dscapture-ext.cxi` | addresses from gsp::Gpu instead of registers |
| `22-ext-fb-vram-cacheflush.txt` | `3dscapture-ext.cxi` | only if 20 ghosts: flush the cached VRAM view first (`fb_cache=flush`) |
| `30-ext-sleep-pause.txt` | `3dscapture-ext.cxi` | pause while the lid is shut |
| `31-ext-encode-core1.txt` | `3dscapture-ext.cxi` | encoder on core 1 |
| `32-ext-encode-core2.txt` | `3dscapture-ext.cxi` | encoder on New 3DS core 2 |
| `33-ext-workers-core1.txt` | `3dscapture-ext.cxi` | freeze A/B: all worker threads on core 1 |
| `42-fb-bit31-launch-quiet.txt` | `3dscapture.cxi` | Black 2 start-up: step 15 + the launch hold-off written out (8 s) |
| `44-fb-bit31-max-fps.txt` | `3dscapture.cxi` | frame rate: fast DCT, burst reads, encoder reuse, no CPU budget in the ladder, start at R1 |
| `43-fb-bit31-launch-quiet-max.txt` | `3dscapture.cxi` | Black 2 start-up, long version: 15 s hold-off, 3 s transition quiet, HB every 2 s |

`tools/run_all_selftests.py` checks that every key here is one the
module actually parses.

## Hardware round 1 keys (all default off / unchanged)

| Key | Values | What it does |
|---|---|---|
| `fb_gpu_guard` | `off` (default) / `on` | skip GPU register reads while PDN_GPU_CNT says the GPU is in reset |
| `encode_prio` | `normal` (default, 0x2C) / `low` (0x3E) | encoder thread priority vs the game (0x30) |
| `jpeg_fast` | `off` (default) / `on` | libjpeg JDCT_IFAST forward DCT |
| `fb_burst` | `off` (default) / `on` | 8-word burst framebuffer reads (same bytes) |
| `cpu_budget_pct` | 10..80, default 25 | the governor's CPU budget; thresholds scale (down > 1.6x, soft > 1x, climb at <= 0.6x) |

Always on (they only skip or delay reads, never add new ones): every
latched address/format/stride is checked to fit wholly inside VRAM or
FCRAM before a pixel is read; a failed read backs off 250 ms doubling
to 2 s; a format/stride change waits 300 ms to settle; each slice
re-checks the format/stride registers and abandons the frame if they
changed; and the log is flushed every 100 ms.

Note on `ladder_variant=pinned` (shown as `ladder=pinned` in the
CONFIG line): it picks the rung TABLE (PROTOCOL's R0..R5). It never
locks the rung; the governor always moves along the table with load.

## Hardware round 2 keys

| Key | Values | What it does |
|---|---|---|
| `heartbeat` | `on` (default) / `off` | a `3DSCAP HB` line every 250 ms: where each thread is, flushed at once |
| `poll_relax` | `off` (default) / `on` | capture + network threads at 0x3D (below the game) polling 5-50 ms |
| `worker_core` | `default` / `1` | capture, encoder and network threads on core 1 (-ext CXI only; falls back) |
| `bottom_floor_fps` | 0..10, default 0 | with `screens=both`, the bottom never drops below this rate (PROTOCOL has it off at R4/R5) |

## Hardware round 3 keys (freeze fix diagnostics)

The freeze fix itself is always on: the module no longer runs
libctru's application start-up (no APT sign-up, no HID, a fixed 1 MiB
heap instead of all free system memory). These keys put ONE old
behaviour back each, only to confirm the cause on hardware:

| Key | Values | What it does |
|---|---|---|
| `legacy_appinit` | `off` (default) / `on` | aptInit + hidInit like the old builds (expected to freeze on HOME again) |
| `heap_greedy` | `off` (default) / `on` | grab all free BASE commit like the old builds |

Configs 34 and 35 are step 15 plus each one.

The module also logs every srv notification it receives
(`3DSCAP SRV notification id=0x...`).


## Hardware round 5 keys (sharing the CPU with ports like Black 2)

New defaults: with the -ext build the module tries core 1 (the system
core) behind a probe thread and falls back to core 0 (the default build
cannot use core 1); lowest priorities, the encoder is low
priority, poll_relax is on, a screen change holds BOTH screens for
2 s with no frames started, and the heartbeat line is written once a
second. The game's own networking is never touched (it has its own
soc:U context).

| Key | Values | What it does |
|---|---|---|
| `module_core` | `1` (default) / `0` | 1 = try core 1 (needs the -ext build; probe-checked, else core 0); 0 = always core 0 |
| `heartbeat_ms` | 250..5000, default 1000 | how often the `3DSCAP HB` line is written |

The log now has `3DSCAP BOOT`/`EARLY` first, a `3DSCAP THREAD` line per thread and a `3DSCAP CORE probe` line.
Config 40 = old placement (core 0, normal encoder, fast polling).
Config 41 = extra gentle (5 s quiet, 128 KiB soc buffer, HB every 2 s).

## Round 7 keys (launch hold-off)

On by default. The capture thread samples the size of the APPLICATION
memory region every 40 ms (a kernel info query: no GSP, no vblank, no
GPU register, works with or without a viewer and with any capture
source). With no app running it is about 0; an app starting commits its
memory in a few ms, long before its first frame. That "no app -> app"
edge opens a quiet window; ordinary allocations inside a running game
never do (2 MiB up / 512 KiB down hysteresis).

While the window is open the module is fully idle: no framebuffer or
GPU register reads, nothing encoded (a frame that was in flight is
discarded without counting as a drop or abort, and its frame counter is
handed back so the viewer sees no gap), capture and encoder threads
asleep, network polled every 100 ms instead of 10-50 ms (queued frames
still go out; discovery still answers), no heartbeat SD writes, and the
governor keeps no score (nothing counts as a clean or busy second). The
game's own networking is never touched; the module's own soc:U context
is the only one it uses. It never registers a GSP vblank/interrupt
queue or runs libctru's gfx/gsp event thread (`check_no_gsp_events.py`
fails the build if that ever changes). At the end the capture side
forgets the old layout, so the new game's screens are learned silently
instead of triggering another settle + quiet.

| Key | Values | What it does |
|---|---|---|
| `launch_quiet_ms` | 0..30000, default 8000 (0 = off) | how long the module stays idle after an app starts |

Log lines: `3DSCAP QUIET watch=on signal=app-memory ...` (once),
`3DSCAP QUIET begin t=... why=app-start app_used=... ms=...`,
`3DSCAP QUIET end t=... app_used=...`, `3DSCAP QUIET app-exit ...`
(first 40), and heartbeat stage `quiet` for the capture thread.
Layout changes (screen format/stride) keep their own, shorter hold
(`transition_quiet_ms`, default 2 s) as before; with the app-memory
signal in place they are a backup for launches from inside the
Homebrew Launcher, where no new process is created.

## Round 7 keys (frame rate)

| Key | Values | What it does |
|---|---|---|
| `cpu_governor` | `on` (default) / `off` | off = CPU load never moves the ladder; drops, aborts, send latency and backlog still do |
| `ladder_start` | 0..5, default 2 | rung a session starts at (clamped by fps_cap / jpeg_quality; with quality 75, R0 (q80) is skipped, so 0 means R1) |

Always on: RGB565 full-res frames convert with one halfword load per
pixel and no per-pixel format switch (byte-identical output, tested).
Why the frame rate was low: the governor sat on R5 (10 fps top, q40)
because encoding used ~50 % of a core against a 25 % budget; at R5 the
encoder cannot climb (needs <= 15 % CPU), so cpu_governor=off + the
speed toggles (config 44) is the fix. Not done yet: duplicate-frame
skipping and event-driven pacing.

## Motion preview and compact builds

Run `bash build.sh COMPACT=1` in module-stream. Use the default
`3dscapture.cxi` in the module location listed in `PLACEMENT.txt`, with
[profile 45](45-fb-bit31-motion.txt) as `/3ds-capture/config.txt`.
Back up both files before replacing them. Restore the pair to roll back.

Motion sends 200x120 and 160x120 JPEGs. Witness enlarges the preview.
Thin vertical details can disappear because the module reads one source
column per output column and averages two vertical samples. M0 through M5
target 30/20, 25/15, 20/10, 16/8, 13/6 and 10/5 fps. The 55% governor
threshold applies to timed capture and JPEG work on one core. It is a
soft threshold. The lowest rung can still exceed it. Existing profiles
retain their sampling rules.

The compact build uses a 128 KiB queue and a 64 KiB JPEG limit.
Both builds keep the 384 KiB heap and 64 KiB linear heap. Motion mode
reserves 256 KiB for sockets even with an older profile. On hardware
the 64 KiB profile answered discovery but TCP accept returned ENOMEM. Oversize JPEGs drop.
Use the regular build for high-quality full-size streaming.
The launcher CIA requests 124 MiB for itself on New 3DS. Each game has
its own application memory mode.

For a compatibility test, launch each game from HOME after a cold boot
without capture, then repeat with capture running. Compare the same
game build and launch order. Allow 12 seconds for each launch pause,
then stream the same scene for at least 30 seconds. Compare per-screen
counter deltas over time, drops, util_pct, read_us_avg and enc_ms_avg.
QUIET begin logs app_limit in bytes. Compare it with the game's own
memory log. A reboot ends the module session.
