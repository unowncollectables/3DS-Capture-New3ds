# STREAM-IMPL.md — Lane 11: sysmodule streaming build (capture stubbed)

**Build:** `3dscapture.cxi` (local build artifact; on-SD name is
`00040130000CAA02.cxi` — see identity/filename below), 388,096 bytes,
SHA-256
`b19290ef0736469a0d33445d48611b534b6f99af4459526ee99716c780f166a8`
**Program ID:** `00040130000caa02` · **Product code:** `CTR-CAPT-STREAM`
**Rebuild:** `./build.sh` in this directory (chain copied from
`lanes/buildchain/`: Makefile, build.sh, tools/makerom + ctrtool,
verify_cxi.py — BUILDCHAIN.md §7 followed).

**Honesty:** Azahar cannot run sysmodules. Nothing here is
hardware-proven. The first real test is Nate's dev-unit run, and the
boot log (`sdmc:/3ds-capture/capture.log`) is designed to testify
about that run even if the picture fails (DESIGN.md §8.3).

## Real vs stubbed

| Component | State |
|---|---|
| Config parsing (`sdmc:/3ds-capture/config.txt`, ARCHITECTURE §5 keys/defaults/clamps/warn lines) | **Real** |
| Self-test boot log to `sdmc:/3ds-capture/capture.log`, ARCHITECTURE §6.2 format | **Real** (FB lines adapted, see Deviations) |
| Four-thread structure — Supervisor (main) / Capture / Encode / Network; log = RAM ring flushed only by Supervisor | **Real** |
| JPEG encode via the encoder lane's wrapper (`jpeg_slice_encoder.c`, libjpeg-turbo 3.1.3 from devkitPro portlibs, baseline, 4:2:0, force-baseline, fixed staging, overflow = drop frame, errors as return codes) | **Real** |
| WCF2 stream server, TCP 39733 (configurable): 32-byte header packing per PROTOCOL §2.3, per-screen counters consumed at capture-begin (§2.5), CRC-32 (§2.7 — host test vector `crc32("123456789") = 0xCBF43926` verified), STREAM_END packet, one-viewer rule, TCP_NODELAY, 250 ms send deadline, inbound bytes discarded | **Real** |
| Ladder governor (PROTOCOL §5.2/§5.3): rungs R0–R5, sessions start at R2 (§5.5), encode-phase CPU accounting, step-down triggers (hard/soft), 10-clean-seconds step-up, 10 s post-step-down dwell, config caps as eligibility filter | **Real** |
| Discovery responder, UDP 39734 (PROTOCOL §6.1): lifted from `spike2-disc/source/probe.c`, protocol version byte now **2** | **Real** (rate-limit note below) |
| **Capture** | **STUBBED — synthetic.** Behind `capture.h`; `capture_synth.c` generates the spike trees' patterns in-module (top: 8 colour bars, sweeping white bar, bouncing orange box, green 16-bit counter; bottom: 6 stripes, horizontal sweep, cyan box, yellow border, magenta counter), emitted directly as upright RGB888 slices. The probe-proven real framebuffer path drops in behind the same interface without touching any other file. |

## Memory accounting — which table, and the total

**Followed: PROTOCOL.md §3.3 arena** (not the ARCHITECTURE.md §3 map —
the two disagree; PROTOCOL's is the normative wire-side budget and the
task pinned PROTOCOL for the stream path). All buffers static, one
allocation at init, no per-frame heap allocation except libjpeg's own
pools (bounded by the arena's encoder-workspace line).

| Item | Bytes |
|---|---|
| Slice buffers 2 × 38,400 (§3.3) | 76,800 |
| JPEG staging (§3.3) | 163,840 |
| Send ring (§3.3) | 262,144 |
| JPEG encoder workspace (§3.3 cap; encoder lane measured peak 55,936) | ≤ 65,536 |
| Socket + discovery (§3.3) | 8,192 |
| Log ring (§3.3) | 16,384 |
| Counters/governor/misc (§3.3) | 4,096 |
| **PROTOCOL arena subtotal** | **596,992** |
| Deviation: contiguous TX copy buffer (ring wrap makes a packet non-contiguous; the send path copies it out rather than doing two-part sends) | +163,872 − 8,192 already counted → **+155,680** |
| Deviation: boot-only capture-checksum scratch (38,400, slice-0 buffer in `capture_synth.c`) | **+38,400** |
| Thread stacks (main 32,768 RSF + Capture 8,192 + Encode 16,384 + Network 8,192) | 65,536 |
| soc:U context (service-owned, handed to `socInit`) | 524,288 |
| **TOTAL** | **1,380,896** |

Ceiling (DESIGN §4.1): 1,572,864 B. **Headroom: 191,968 B.**
Cross-check: ELF BSS is 0x135EA0 = 1,269,408 B, consistent with the
static rows above plus ~24 KB of libctru/newlib statics. The boot log's
MEM line reports 1,380,896.

## Services / FS permissions — as built (ctrtool ACI dump)

- **Service access: `srv:`, `fs:USER`, `soc:U` — nothing else.**
- **FS access: `0x00000000008080` — Direct SDMC + Direct SDMC (Write
  Only).** SDMC read/write only; no NAND, no title, no save-data, no
  gamecard access of any kind. The module's only file paths are
  `sdmc:/3ds-capture/config.txt` (read) and
  `sdmc:/3ds-capture/capture.log` (write).
- Memory Type **BASE** (sysmodule pool), RunnableOnSleep **YES**,
  handle table 0x40, syscall allowlist = buildchain hello list +
  CreateMemoryBlock/MapMemoryBlock/UnmapMemoryBlock (soc + thread
  shared memory). No ARM9 capabilities, no interrupts.
- Init failure behaviour (ARCHITECTURE §7): fatal classes (srv denied,
  thread-create failure, socket/bind failure) log
  `SELFTEST result=INERT` and park forever — no exit/abort path is
  ever taken. `soc` not ready is retried with 1→2→5→15 s backoff in
  the Network thread (WAIT_SOC state). Config absent/malformed =
  defaults + warn lines, never fatal.

## Verification

- `tools/ctrtool 3dscapture.cxi` — NCCH valid; ExeFS single `.code`;
  program/product IDs as above; ACI exactly as listed above.
- `python3 verify_cxi.py 3dscapture.cxi` — **PASS** (NCCH magic,
  content size == file size, exheader SHA-256 matches NCCH header,
  text loads at 0x00100000).
- CRC-32 host check: `0xCBF43926` for `"123456789"` (PROTOCOL §2.7
  test vector) — PASS.
- Clean rebuild from `./build.sh clean && ./build.sh` reproduces the
  CXI (384,000 bytes; hash above — note BUILDCHAIN.md's caveat that
  the NCCH RSA signature makes size + ctrtool dump the stable
  fingerprint if a future rebuild's hash differs).

## Deviations from PROTOCOL / ARCHITECTURE, and why

1. **Memory table:** PROTOCOL §3.3 arena followed; ARCHITECTURE §3's
   map (ping-pong 256 KiB staging, descriptor ring, RGB565 slice
   buffers) not followed — the documents conflict and PROTOCOL is
   normative for the stream path. Two overruns vs the arena are
   itemised above (TX copy buffer, checksum scratch); total stays
   under the DESIGN §4.1 ceiling.
2. **Thread count:** ARCHITECTURE's four threads (Supervisor +
   Capture + Encode + Network) implemented, vs PROTOCOL §5.1's "exactly
   two streaming threads" — ARCHITECTURE governs the internal thread
   model per the lane brief; the governor still runs on a 500 ms
   evaluation tick and no rung change creates a thread.
3. **Config defaults:** ARCHITECTURE §5 wins where it differs from
   PROTOCOL §5.2's defaults: `jpeg_quality` default **75** (so R0/q80
   is ineligible under a default config; effective ceiling is R1 —
   sessions still start at R2, which is eligible) and `screens`
   default **top** (bottom frames only flow with `screens=both|bottom`).
4. **Boot-log FB lines:** with capture synthetic, the §6.2 FB address
   line reports `result=SYNTHETIC` with phys 0, the read line reports
   `method=synthetic result=OK` with the pattern checksum, and the
   verdict is `SELFTEST result=DEGRADED reason=synthetic-capture`.
   A real-capture build restores ADDR_OK/FAIL semantics.
5. **Discovery rate limit:** PROTOCOL §6.1's 1-response-per-source-IP-
   per-50 ms limit is **not** implemented — the lifted spike responder
   answers every valid probe (its poll loop drains all pending
   datagrams). A /24 sweep is unaffected (one probe reaches this
   console); the limit matters only under probe flooding. Flagged for
   the real-capture integration pass.
6. **CPU accounting buckets:** busy ticks accumulate into the trailing
   window from the Encode thread (capture-slice generation + encode +
   finish — with synthetic capture, generation *is* the capture cost);
   the 1 s trailing figure is two 500 ms subwindows summed by the
   Supervisor. `enc_ms_avg` in STATS is reported as 0 in this build
   (frames_ok/frames_dropped/utilisation are real).
7. **Program ID / filename — Option B identity (Nate, Dec 11, 2026):**
   Program ID is `00040130000caa02` (UniqueId `0xCAA`, TitleInfo
   Version 2 in `stream.rsf`; the TID ends in `02` per DESIGN.md
   §9.9(b) — a direct LaunchTitle of a `00040130` TID ending in `01`
   panics PM). The module keeps its OWN identity and is **launched
   by the Option B launcher via `pm:app` LaunchTitle, NOT at boot**.
   On-SD filename is `00040130000CAA02.cxi` in `/luma/sysmodules/`
   (the loader builds that path from the requested TID). The friendly
   name `3dscapture.cxi` is retired for the Option B shape — it
   remains only as the local build artifact name in this directory.
   The superseded `00040130000caa01` artifact is preserved under
   `build/superseded-caa01/` and is retired (landmine TID, never
   package).

## Files

- `3dscapture.cxi` — the built module (not a hardware package; no
  PLACEMENT.txt/REMOVAL.txt packaging was done in this lane).
- `source/` — `main.c` (Supervisor/config/log/governor), `encode.c`
  (Capture+Encode), `net.c` (Network/ring/server), `capture.h` +
  `capture_synth.c` (the stub behind the interface), `crc32.c/.h`,
  `jpeg_slice_encoder.c/.h` (encoder lane drop, unmodified),
  `probe.c/.h` (spike2-disc drop, unmodified; version passed at init).
- `stream.rsf`, `Makefile`, `build.sh`, `tools/`, `verify_cxi.py`.

---

## Addendum — 2026-12-11 (Shift 2, DOC-FIX): superseded build figures

The build described at the top of this file (384,000 B, SHA-256
`2717ef31…`) was the Shift 1 build. The **current** build is
`3dscapture.cxi`, **388,096 B**, SHA-256 `614e4def…` (full hash in
`lanes/s2-hardening/HARDENING.md`), incorporating the Shift 2 B1+B3
changes. Current records: `lanes/s2-module/STREAM2-CHANGES.md` (what
changed and why) and `lanes/s2-hardening/HARDENING.md` (hardening /
fault-injection results). Current memory accounting: **1,401,144 B
of the 1,572,864 B ceiling** (headroom 171,720 B), superseding the
1,380,896 B total in the table above. The body of this file is left
as the Shift 1 record; this addendum is the pointer to current truth.

---

## Addendum — 2026-12-11 (Lane S4-MOD): Option B identity rename

`stream.rsf` TitleInfo Version 1 → 2 (UniqueId `0xCAA` and CoreVersion
2 unchanged), rebuilt via `./build.sh`. **Current build:**
`3dscapture.cxi`, **388,096 bytes**, SHA-256
`b19290ef0736469a0d33445d48611b534b6f99af4459526ee99716c780f166a8`,
program ID `00040130000caa02`. `python3 verify_cxi.py 3dscapture.cxi`
reports program id `00040130000caa02` and **PASS**. This supersedes
the Shift 2 build hash `614e4def…` above for the same source (only
the RSF Version / program ID changed). Identity/filename: see
Deviation 7 above — on-SD `00040130000CAA02.cxi` in
`/luma/sysmodules/`, launched by the Option B launcher via `pm:app`
LaunchTitle, NOT at boot; `3dscapture.cxi` is retired as the on-SD
name for this shape. The superseded caa01 CXI/ELF (388,096 B,
SHA-256 `614e4def9f9d7bd157d44a8adb37c7edebfc46f9a75b4de3e315473709ab6965`)
are preserved in `build/superseded-caa01/` with a README noting they
are retired (landmine TID, never package). No test package was
staged in this lane.

---

## Addendum — 2026-12-11 (Lane S4-MOD2): clean-shutdown fix (gap 7a)

Closes the gap named in `lanes/s4-b-mechanism/MECHANISM.md` §7(a):
the supervisor watched `g.shutdown_req`, but nothing in the tree ever
set it, so a `pm:app` TerminateTitle would only have ended the module
by PM's timeout-then-force-kill, with no clean log flush / socket
close / STREAM_END. **What changed (one thread, one flag producer):**
`source/main.c` gains one dedicated thread, `shutdown_watch_thread`,
spawned alongside the existing workers via the tree's existing
`threadCreate` pattern (8,192 B stack, priority `base_prio + 4`,
core -2). It blocks on `srvReceiveNotification`; on notification
`0x100` it sets `g.shutdown_req = 1` and exits; any other
notification is ignored and the watch resumes, and a failed receive
sleeps 100 ms and retries rather than spinning. Every consumer of
the flag already existed (supervisor loop, network, encode) and is
unchanged; the dead stub watch block in the supervisor loop was
removed and its comment now points at the watch thread. The watch
thread is included in the existing thread-create failure check
(parks INERT like the other workers). The boot MEM line's accounted
total rises by the one new 8,192 B stack: 1,401,144 → **1,409,336 B**
of the 1,572,864 B ceiling (headroom 163,528 B). No new service, no
new syscall, no exheader/RSF change of any kind — `stream.rsf` is
exactly as S4-MOD left it (Version 2, program ID
`00040130000caa02`, services `srv:` / `fs:USER` / `soc:U`).

**Current build:** `3dscapture.cxi`, **388,096 bytes**, SHA-256
`b32550117699e384c92669466c02a934c7416e093d257eb499f486c270c79da5`,
program ID `00040130000caa02`. `python3 verify_cxi.py 3dscapture.cxi`
reports program id `00040130000caa02` and **PASS**.
**Exheader identity:** `tools/ctrtool -i` diffed against the S4-MOD
build (`b19290ef…`) — identical in every field except code/hash-derived
values: NCCH signature, exheader hash, ExeFS hash, `.code` section
hash, and code text size `0x539A8` → `0x53A28` (+0x80; text pages,
ro/data sizes, BSS and stack unchanged). Services
{`srv:`, `fs:USER`, `soc:U`}, FS access `0x8080`, syscall list, core
version 2, and program/product IDs are unchanged. The superseded
S4-MOD build (388,096 B, SHA-256 `b19290ef…`, CXI+ELF) is preserved
in `build/superseded-caa02-noshutdown/` with a one-line README
noting it predates the shutdown fix. No test package was staged in
this lane.

---

## Addendum — 2026-12-12 (Lane S5-LADDER-MODULE): half-res ladder variants behind a switch

Implements `lanes/s4-polish/PROTOCOL-AMENDMENT-HALFRES.md` §3/§4
**behind a config switch only** — the amendment is still a
PROPOSAL, NOT ADOPTED, and PROTOCOL.md is unchanged. New config
key `ladder_variant = pinned | halfres_a | halfres_b`, **default
`pinned`** (the adopted R0–R5 ladder; the unchanged Shift-2 host
suite passes against the new governor, proving byte-for-byte
pinned behaviour). `halfres_a` is amendment Q1(a) (R0–R4 +
R5′/R6′/R7′ half-res replacing R5-full); `halfres_b` is Q1(b)
(R5-full retained between R4 and R5′). At ′ rungs the synthetic
capture path produces fused convert+downsample half-res frames
(200×120 / 160×120, box-mean over RGB888, truncating `acc/4` —
host-proven byte-identical to the two-step reference), signalled
per amendment §4: width/height carry the scale, flags bit 3
`RES_HALF`, `slice_count` 4, CRC/counters unchanged. Header
packing was factored into pure `wire.c` for host testing.
Full record: `lanes/s5-ladder-module/LADDER-MODULE.md`
(213 host checks, all PASS).

**Current build:** `3dscapture.cxi`, **388,096 bytes**, SHA-256
`e8e586b01824ed356cbba408b5a3db6a64da3172e20e5434452dd94035688212`,
program ID `00040130000caa02`. `verify_cxi.py` PASS. Exheader
diffed against the AUDIT-5 build (`b3255011…`): identical except
code/hash-derived values (text `0x53A28 → 0x53E90`, ro
`0x765C → 0x783C`); services {`srv:`, `fs:USER`, `soc:U`}, FS
`0x8080`, syscalls, BSS unchanged — **zero exheader delta, memory
accounting delta 0 B** (total stays 1,409,336 B). **This CXI is a
tree artifact awaiting Nate's Q1 ruling; Test Package #6 was NOT
re-staged and its audited CXI is untouched.** Note: this lane's
`build.sh clean` deleted the `build/superseded-caa01/` and
`build/superseded-caa02-noshutdown/` artifact pairs; recovery
status is documented in LADDER-MODULE.md §7.
