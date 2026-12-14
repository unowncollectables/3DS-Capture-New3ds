# BRANCH: gx-transfer — GX display transfer is the (only) capture mechanism

**Status: BRIEF-ONLY + compile-checked scaffold. No CXI pre-built —
deliberately (grant gate, §1).** Cold-executable.

## Activation — the exact log lines

From Test Package #5's `app-probe.log`:

```
3DSCAP PATH name=gx-transfer result=WORKS reason=transfer-nonzero
```

Sub-branches:
- **B4a — gx-transfer WORKS + a direct-read path also WORKS**
  (verdict O3): GX is proven but direct read is cheaper and holds
  no GPU right. **Action: none** — ship the direct-read branch;
  record GX as the fallback mechanism in the session record.
- **B4b — gx-transfer WORKS + no direct-read path WORKS**
  (triage addendum §3 "GX-only"): execute §§2–5.
- **B4c — gx-transfer FAULTED reason=queue-timeout:** GX is
  *unproven, not disproven* (addendum §2). Do NOT execute this
  brief. Desk task first: read `src_kind=` in the log's
  `3DSCAP PROBE2 gx-transfer src_kind=…` line; if it is
  `bit31-window`, the source VA was one GSP cannot translate
  (PROBE2-IMPL D2) — a revised probe run with the static/formula
  source is the next step, via the truncated-faulted branch's
  config discipline. If `src_kind=static-window` or `formula-vram`,
  report to Nate: the transfer mechanism itself timed out in the
  app vehicle; a CXI-vehicle GX attempt is a decision, not a lane
  action.

## 1. Why no CXI is pre-built

Two gates, either sufficient: (a) the streamer lacks the
`gsp::Gpu` exheader grant (same Nate decision as
`../gsp-info/BRIEF.md` §3.1 — one decision covers both branches;
if it was already taken there, cite it, do not re-ask); (b) GX
capture holds the GPU right once per frame — a coexistence
question against the running title (DESIGN §5.5) that only a
hardware run can price, so the first build is a measurement build,
not a product build. Pre-built instead: `capture_gx.c` — probe2
V6's machinery adapted behind `capture.h` (TryAcquireRight
non-blocking, relay queue, GX cmd 3, unconditional ReleaseRight,
fetch-once-per-frame, de-rotation from our own buffer),
**compile-checked clean** 2026-12-13 with:

```
DEVKITARM/bin/arm-none-eabi-gcc -march=armv6k -mtune=mpcore \
  -mfloat-abi=hard -mtp=soft -D__3DS__ -I$DEVKITPRO/libctru/include \
  -I<module-stream>/source -c capture_gx.c     # exit 0
```

## 2. Inputs

- The activating `app-probe.log` (note its `src_kind=` line — the
  variant must use the same source kind that worked).
- `capture_gx.c` (this folder); `../shared/capture_real.inc` (for
  address discovery + the half-res box-mean path).
- Nate's `gsp::Gpu` grant decision (see §1a).

## 3. Steps

1. Copy `module-stream/` fresh to the working lane folder.
2. Drop in `capture_gx.c` (delete `capture_synth.c`); wire address
   discovery: `capture_init()` additionally runs the bit31 register
   read from `capture_real.inc` (include it with a renamed
   namespace or copy the register block — do not link both capture
   implementations) and calls `gx_set_source(top_pa, fmt, stride)`.
   If the activating log's `src_kind` was `formula-fcram-linear`
   (FCRAM framebuffer), stop: `gx_set_source` only implements the
   VRAM/static source; extend it per probe2 V6's formula and note
   the extension in the build record.
3. Half-res: replace `capture_gx.c`'s black-frame half-res stub
   with the box-mean-over-RGB888 path from `capture_real.inc`
   operating on `g_frame_buf`. Gate: host-test the change with
   `../shared/host_test_capture.c`'s method (stored-layout fixture
   in, upright half-res out).
4. Bottom screen: the scaffold is top-only. Add the bottom transfer
   (GX_BUFFER_DIM(240, 320), bottom PA/VA, second fetch per frame
   at the bottom rung rate) — or explicitly scope the first build
   top-only in its README and config default `screens=top`.
5. RSF: add `- "gsp::Gpu"` to `ServiceAccessControl`. Confirm the
   SVC list already carries what V6 uses (CreateEvent,
   MapMemoryBlock, UnmapMemoryBlock, CreateMemoryBlock,
   WaitSynchronization, SendSyncRequest, Flush/InvalidateProcess
   DataCache) — **check against `stream.rsf`: Flush/Invalidate
   ProcessDataCache (84/85) are NOT in the streamer's list** (they
   are in probe2's). Adding SVC capabilities is part of the same
   grant decision in step §1a — present both additions together.
6. Build + verify: `./build.sh` clean; `verify_cxi.py` PASS;
   ctrtool exheader diff vs the current streamer = service list +
   the two SVC lines + signature/hash/code-size only. Any other
   delta = stop, report.

## 4. §0 treatment required before packaging

Full audit round (AUDIT-4 form, non-building lane): FS sweep
(SDMC only — this layer opens no archive), string scan, exheader
from the binary, and the V6-specific checks from AUDIT-4 §5:
TryAcquireRight is the only right call; ReleaseRight unconditional
in straight-line code after every acquire, on success and failure
paths; GX destination is the module's own linear buffer in every
command (grep `gxcmd[2]` assignments); no `gspInit` symbol outside
discarded sections.

## 5. First hardware run = measurement, not product

The package card for the first GX streamer run must ask for: the
boot log, one title Nate names as core-hungry (DESIGN §5.5
coexistence), and his feel verdict on the game (frame pacing with
the right being taken per frame). Governor evidence to read from
the log: STATS `enc_ms_avg` and drop counts vs the synthetic
build's baseline. If the game feels the module, this branch drops
to fallback status behind any direct-read path, permanently.
Dev unit only; red XL excluded by name, as always.
