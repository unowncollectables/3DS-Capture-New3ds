# CODE AUDIT — 3DS Capture (DESIGN.md §0.3 gate)

This document is the written code audit DESIGN.md §0.3 requires: the
package verifier (`tools/verify_package.py`, §8.2) proves file-set facts
only and explicitly cannot prove the shipped code performs no NAND
writes at runtime. This audit is that proof obligation, discharged by
reading the code.

**Classification key**

- **SD-ONLY** — a write (or the only write path) whose destination is on
  the SD card (`sdmc:/…`).
- **USERLAND-SAFE** — no storage write at all, or a write confined to the
  process's own RAM / own framebuffers / a network socket / a
  caller-owned RAM buffer; uses only services an ordinary userland
  .3dsx app (or, for the sysmodule skeleton, the services its exheader
  declares) normally uses.
- **FLAGGED** — a NAND path string, a non-SDMC fs archive, an AM/title,
  FIRM/boot or NS operation, a write destination outside `sdmc:/`, or a
  service a .3dsx userland app should not need. Each flagged item names
  the exact file:line and why.
- **OPEN ITEM** — not classifiable as clean or flagged from the audited
  source alone; the question is stated explicitly. Open items are not
  reassurance and are not findings of violation.

**Method (all rounds):** every file in each in-scope tree read in full;
plus mechanical sweeps over the same files for (a) every
libctru/svc entry point, (b) every `fopen`/`open`/write-family call,
(c) every string literal containing a path or archive reference,
(d) raw svc numbers / inline asm / archive-ID constants / AM/NS/FIRM/
savedata/extdata identifiers. Line numbers are 1-based against the
files as they existed on the audit date. No audited source was modified.

**Scope honesty (applies to every round):** this is a *source* audit of
the named trees. Library internals (libctru, newlib, libjpeg-turbo) are
not in scope except where a tree's own code configures them; where a
verdict depends on library behaviour, that dependence is stated.
For the .3dsx spikes, the service grants a .3dsx actually receives come
from the homebrew-launcher descriptor chain, which is not part of
these trees; the audit covers what the source *asks for and does*.

---

## ROUND 1 — 2026-12-11 — existing console-side source

Scope: `spike/source/`, `spike2-bottom/source/`, `spike2-disc/source/`
(incl. `probe.c`), `lanes/buildchain/source/` (hello sysmodule) +
`hello.rsf`, `lanes/encoder-hosttest/encoder/jpeg_slice_encoder.c/.h`.

### Tree 1 — `spike/source/main.c` (157 lines, SPIKE #1 .3dsx)

**(1) Services / sessions used**

| Call site | Service (via libctru) | Class |
|---|---|---|
| `gfxInitDefault()` L95, `gfxGetFramebuffer` L124, `gfxFlushBuffers`/`gfxSwapBuffers` L126, `gspWaitForVBlank()` L149, `gfxExit()` L155 | gsp (own process's framebuffers) | USERLAND-SAFE |
| `consoleInit(GFX_BOTTOM, NULL)` L96 | gsp (bottom-screen text console, own fb) | USERLAND-SAFE |
| `aptMainLoop()` L121 | apt | USERLAND-SAFE |
| `hidScanInput()` L122, `hidKeysDown()` L123 | hid | USERLAND-SAFE |
| `socInit()` L106, `socExit()` L155; BSD `socket/bind/listen/accept/send/close` L111–154 | soc | USERLAND-SAFE |
| `svcGetSystemTick()` L38, L94, L120, L140 | raw svc (tick read only) | USERLAND-SAFE |
| `fopen` L99 (via newlib/libctru stdio) | fs — SDMC archive only, driven by the `sdmc:/` path below; no fs call, archive ID, or `FSUSER_*` symbol appears in the source | SD-ONLY |

No `srv*` calls in source (libctru internal). No AM, NS, fs-archive,
cfg, ps, or any other service is named or called anywhere in the file.

**(2) File paths opened or referenced**

- L32: `#define LOG_PATH "sdmc:/3ds/witnesscast-spike/spike.log"` —
  the **only** path string in the file. Opened once, L99
  `fopen(LOG_PATH, "w")`.
- No other path, format-string path, or archive reference exists
  (mechanical sweep: the only string literal containing `/` or `:`
  that is a path is L32; all others are log/printf text).

**(3) Write operations and destinations**

| Write | Destination | Class |
|---|---|---|
| `fopen(..., "w")` L99; `fprintf`/`vfprintf` L39–40, `fputc` L41, `fflush` L42, `fclose` L152 — all through the single `logFile` handle | `sdmc:/3ds/witnesscast-spike/spike.log` | SD-ONLY |
| `send()` via `send_all` L79, used L91–92 | TCP socket to the connected PC viewer (port 39733) — network, not storage | USERLAND-SAFE |
| `memset`/pixel writes L56–75 to the pointer from `gfxGetFramebuffer(GFX_TOP, …)` L124 | the app's **own** top framebuffer | USERLAND-SAFE |
| `printf` L97–147 | own bottom-screen console (framebuffer) | USERLAND-SAFE |

**Findings: none.** No NAND path string, no non-SDMC archive, no write
destination outside `sdmc:/`.

**Verdict: CLEAN.**

### Tree 2 — `spike2-bottom/source/main.c` (207 lines, SPIKE #2 .3dsx)

**(1) Services / sessions used** — identical set to Tree 1:
gsp via `gfxInitDefault` L127, `gfxGetFramebuffer` L160–161 (TOP and
BOTTOM), `gfxFlushBuffers`/`gfxSwapBuffers` L167, `gspWaitForVBlank`
L198, `gfxExit` L205 (USERLAND-SAFE); apt via `aptMainLoop` L157
(USERLAND-SAFE); hid L158–159 (USERLAND-SAFE); soc via `socInit` L139,
BSD sockets L143–203, `socExit` L205 (USERLAND-SAFE);
`svcGetSystemTick` L45, L126, L153, L190 (USERLAND-SAFE); stdio `fopen`
L133 → fs/SDMC as in Tree 1 (SD-ONLY). No other service is named or
called. (Note: unlike Tree 1 there is no `consoleInit` — L129–132
comment states the bottom framebuffer is streamed, not a console.)

**(2) File paths**

- L39: `#define LOG_PATH "sdmc:/3ds/witnesscast-spike2-bottom/spike2.log"`
  — the only path string in the file. Opened once, L133
  `fopen(LOG_PATH, "w")`.

**(3) Writes**

| Write | Destination | Class |
|---|---|---|
| `fprintf`/`vfprintf` L46–47, `fputc` L48, `fflush` L49, `fclose` L202 via `logFile` | `sdmc:/3ds/witnesscast-spike2-bottom/spike2.log` | SD-ONLY |
| `send()` via `send_all` L108, used L121–122 | TCP socket, PC viewer, port 39733 | USERLAND-SAFE |
| `memset`/pixel writes L71–103 to own TOP (L160) and BOTTOM (L161) framebuffer pointers | own framebuffers | USERLAND-SAFE |

**Findings: none.**

**Verdict: CLEAN.**

### Tree 3 — `spike2-disc/source/` (`main.c` 184 lines, `probe.c` 120 lines, `probe.h` 80 lines)

**`main.c` — (1) Services:** identical set to Tree 1: gsp
(`gfxInitDefault` L109, `gfxGetFramebuffer` L144,
`gfxFlushBuffers`/`gfxSwapBuffers` L146, `gspWaitForVBlank` L174,
`gfxExit` L182), `consoleInit` L110, apt (`aptMainLoop` L141), hid
(L142–143), soc (`socInit` L120, BSD TCP L125–181, `socExit` L182),
`svcGetSystemTick` (L44, L108, L140, L164), stdio `fopen` L113 →
fs/SDMC. Plus calls into `probe.c` (`probe_init` L132, `probe_poll`
L152, `probe_close` L179) — see below. All USERLAND-SAFE except the
log, SD-ONLY.

**`main.c` — (2) Paths:** L38:
`#define LOG_PATH "sdmc:/3ds/witnesscast-spike/spike.log"` — the only
path string; opened once, L113 `fopen(LOG_PATH, "w")`. (Same folder
and filename as Tree 1 by design — this tree is SPIKE #1 + the
discovery responder.)

**`main.c` — (3) Writes:** log writes via `logFile` (L45–48, L178) →
SD path above (SD-ONLY); `send()` via `send_all` L93 → TCP socket
(USERLAND-SAFE); framebuffer writes L67–86 → own top framebuffer
(USERLAND-SAFE); `printf` → own bottom console (USERLAND-SAFE).

**`probe.c` / `probe.h` — (1) Services:** none. No libctru include, no
svc, no service name anywhere in either file. Only BSD/POSIX socket
calls (`socket` L50, `bind` L60, `fcntl` L68, `recvfrom` L77,
`sendto` L84, `connect` L97/L101, `send` L98, `close` L61/L69/L113),
which ride on the `soc` session `main.c` already opened.
**(2) Paths:** none — no file is opened, named, or referenced; the
claim at `probe.h:24` ("no file or NAND access of any kind inside
this module") is verified true for `probe.c` as written.
**(3) Writes:** `sendto`/`send` of a fixed 12-byte response
(`probe.c` L84/L98) → UDP socket, unicast back to the prober's source
address/port only (USERLAND-SAFE). The `connect()`+AF_UNSPEC
disconnect fallback (L97–102) changes only the socket's peer, not any
storage. `memcpy` writes are to caller/stack buffers in RAM.

**Findings: none** (both files).

**Verdict: CLEAN.**

### Tree 4 — `lanes/buildchain/` hello sysmodule (`source/main.c` 31 lines + `hello.rsf` 82 lines)

**(1) Services / sessions used (source)**

| Call site | Service | Class |
|---|---|---|
| `srvInit()` L14, `srvReceiveNotification()` L18, `srvExit()` L23 | `srv:` — the only service touched | USERLAND-SAFE (and the only one declared, below) |
| `svcSleepThread()` L21, L28 | raw svc (sleep only) | USERLAND-SAFE |

No other libctru init (`gfx`/`soc`/`fs`/`apt`/`hid` …) is called. No
`fopen`, no stdio, no file call of any kind exists in the file.

**(2) File paths:** none. The file contains no path string at all.

**(3) Writes:** none to any storage. The process registers with
`srv:`, waits for notification `0x100` (exit), and sleeps. If `srvInit`
fails it sleeps forever (L25–29) — inert by construction.

**(4) RSF / exheader vs the lane's report** — the task-specific check.
`hello.rsf`:

- L75–76: `ServiceAccessControl:` contains exactly one entry,
  `- "srv:"`.
- L77: `FileSystemAccess:` — **empty** (no entries follow it).
- `SystemControlInfo`: `SaveDataSize: 0KB` (L80); no savedata IDs
  anywhere in the RSF.
- `SystemCallAccess` (30 entries): thread/event/mutex/semaphore/timer
  management, `ConnectToPort` (45), `SendSyncRequest` (50),
  `SleepThread` (10), `ControlMemory` (1), `QueryMemory` (2),
  `ExitProcess` (3), `GetSystemTick` (40), `OutputDebugString` (61),
  etc. **No** syscall in the list performs filesystem, title, or FIRM
  operations; there is no process-memory-control or kernel-escalation
  entry beyond the standard libctru set.
- `InterruptNumbers:` empty. No ARM9 capability fields exist in the
  RSF.
- One informational note, **not** a finding: `Option: UseOnSD: false`
  (L14). This is a makerom packaging flag in the RSF template; it is
  not a NAND-write mechanism and grants no access — the .cxi is
  delivered and loaded as a file on the SD card per DESIGN.md §0.4.
  Recorded here only so nobody has to re-derive it.

**Independent binary confirmation (beyond source):** the lane's own
`ctrtool` was run against the shipped `hello.cxi` during this audit.
Its exheader dump reads: **Service access: `srv:` only; FS access:
`0x00000000000000`; Accessible Savedata Ids: None; System savedata
ids 0; Arm9Capability: none; Allowed interrupts: none**, and the
allowed-syscall list matches the RSF's 30 entries. This **matches the
lane's report** (`BUILDCHAIN.md` §3: "ServiceAccessControl: `srv:`
only … FileSystemAccess: empty"; §5 ACI paragraph: FS access
`0x00000000000000`, no savedata IDs) — the report is accurate.

**OPEN ITEM 4-A (informational, not a violation):** the built
`hello.elf`/`hello.cxi` code image contains, in `.rodata` (ELF file
offsets 0x9040–0x9067), the service-name strings `"APT:S"`, `"APT:A"`,
`"APT:U"`, `"fs:USER"`, `"hid:USER"` alongside `"srv:"` (0x900C), and
libctru apt-related data symbols (e.g. `aptChainloadDeliverArgSize`)
are linked in. These strings are **not** granted by the exheader
(ctrtool dump above: `srv:` only) and are **not** referenced by the
audited `main.c`, which never calls any apt/fs/hid init. They appear
to be dead libctru-linked data. Question for a later round, if the
hello grows toward the real module: *can any libctru CRT/startup path
in this sysmodule build attempt to open one of those sessions before
or outside `main()`?* The kernel/srv would deny such an open under
this exheader, so this cannot become a NAND path under the current
RSF — but the audit records the strings rather than waving at them.

**Findings: none in source or RSF. One open item (4-A), informational.**

**Verdict: CLEAN (with open item 4-A recorded).**

### Tree 5 — `lanes/encoder-hosttest/encoder/jpeg_slice_encoder.c` (141 lines) + `.h` (79 lines)

This is a host-tested library file, not console code: it includes no
libctru header, names no 3DS service, and contains no svc call.

**(1) Services / sessions:** none. Host/console-agnostic C against
libjpeg-turbo's compression API only.
**(2) File paths:** none. No file is opened or named. `stdio.h` is
included at `jpeg_slice_encoder.c:10` solely because `jpeglib.h`
requires `FILE`/`size_t` plumbing (stated in the line's own comment);
no stdio function is called anywhere in the file (sweep: zero
`fopen`/`fprintf`/`fwrite` hits).
**(3) Writes:** the destination manager (`jslice_init_dest` L34,
`jslice_empty_dest` L40, `jslice_term_dest` L48) writes JPEG bytes
**only** into the caller-supplied fixed RAM buffer
(`enc->dest.buf`, set L83–84) and refuses to grow it — on overflow it
sets a flag and returns FALSE so the frame is dropped
(`JSLICE_ERR_FULL`). `calloc`/`free` (L71, L79, L139) are heap RAM.
No write destination outside caller RAM exists in this file.
Library-internal libjpeg file behaviour is out of scope per the scope
note; this wrapper configures no file-backed destination (custom
destination manager, L88–91).

**Findings: none.**

**Verdict: CLEAN.**

### Round 1 — cross-cutting hunt results

Swept explicitly across all five trees, per the §0 hunt list:

- **NAND path strings** (`nand`, `ctrnand`, `twlnand`, `firm0/1`,
  `boot9strap`): **none** in any audited file. The only occurrences of
  the word "NAND" are in comments asserting its absence (spike
  headers, buildchain `main.c:4`).
- **fs archive IDs other than SDMC:** **none** — no `FSUSER_*` call,
  no `ARCHIVE_*` constant, no numeric archive ID anywhere. The spikes'
  only filesystem reach is newlib stdio on an `sdmc:/` path.
- **AM / title services, NS, FIRM/boot operations:** **none** — no
  `am:`, `ns:`, `AM_*`, `NS_*`, title-install, or FIRM identifier
  appears in any audited file.
- **Write destination outside `sdmc:/`:** **none** — every storage
  write in scope lands on the one SD log path per spike; all other
  writes are to own framebuffers, network sockets, or caller RAM.
- **Services a .3dsx userland app shouldn't need:** **none** — the
  spikes use exactly gsp/apt/hid/soc + stdio-fs(SDMC) + the tick svc;
  the sysmodule skeleton uses `srv:` + sleep only, matching its RSF.

### Round 1 — signed verdict block

```
Auditor:        Lane 15 — §0 code audit (this lane)
Date:           2026-12-11
Scope:          Round 1 — spike/source/, spike2-bottom/source/,
                spike2-disc/source/ (incl. probe.c/.h),
                lanes/buildchain/source/ + hello.rsf,
                lanes/encoder-hosttest/encoder/jpeg_slice_encoder.c/.h
Method:         Full read of every file + mechanical sweeps for
                services/svc calls, file paths, write operations,
                NAND/archive/AM/FIRM identifiers; RSF checked against
                BUILDCHAIN.md's report and independently against the
                built hello.cxi via the lane's ctrtool.
Verdicts:       spike/                     CLEAN
                spike2-bottom/             CLEAN
                spike2-disc/ (incl probe)  CLEAN
                buildchain hello + RSF     CLEAN (open item 4-A, informational)
                jpeg_slice_encoder         CLEAN
Flagged items:  none in any tree.
Open items:     4-A (buildchain .rodata service-name strings —
                not granted, not called; question stated in Tree 4).
```

---

<!-- ROUND 2 (module-probe/, module-stream/) appends below this line
     when that follow-up audit is performed. Do not renumber Round 1. -->

---

## ROUND 2 — 2026-12-11 — the two sysmodule trees

Scope: `module-probe/` (`source/main.c` 790 lines, `probe.rsf`,
built `probe.cxi` SHA-256
`f2b9ccc64dd28fc3be477836304fd928af7fb4ebc200b760241a14ba74654d05` —
hash re-verified this round) and `module-stream/` (`source/` —
`main.c` 381, `net.c` 215, `encode.c` 179, `capture_synth.c` 96,
`capture.h` 47, `stream.h` 126, `probe.c` 120, `probe.h` 80,
`crc32.c` 20, `crc32.h` 9, `jpeg_slice_encoder.c/.h` — byte-identical
to the Round 1 Tree 5 files, verified by diff, not re-audited —
`stream.rsf`, built `3dscapture.cxi` SHA-256
`2717ef3112285f1c183bd300a1c64f8d1d6fd27aaa22b46b799433624c781d35` —
hash re-verified this round). Method as Round 1, plus binary
verification: the vendored `lanes/buildchain/tools/ctrtool` was run
against both CXIs by this lane, and both ELFs were inspected with
`strings`/`nm`/`objdump` (devkitARM) for the 4-A question (§3 below).

### Tree 6 — `module-probe/` (Phase 1 probe sysmodule)

**Binary confirmation of PROBE-IMPL.md §3 (ctrtool, run this round;
agrees with the lane's saved `ctrtool-dump.txt`):** Service access
exactly `srv:`, `gsp::Gpu`, `fs:USER`, `soc:U`; **FS access
`0x0000000000008080`** — Direct SDMC + Direct SDMC (Write Only), no
CTR NAND / TWL / savedata / gamecard bits; Accessible Savedata Ids:
None; system savedata ids 0; Savedata size 0; Arm9Capability:
UseDirectSdmc only; Allowed interrupts: none. The RSF
(`probe.rsf`: ServiceAccessControl L74–78, FileSystemAccess
DirectSdmc + DirectSdmcWrite, `SaveDataSize: 0KB`) matches the built
exheader exactly. PROBE-IMPL.md §3's claims are **accurate**.
Syscall allowlist (RSF, 38 entries) is the buildchain-hello set plus
memory-block / data-cache entries (`CreateMemoryBlock`,
`MapMemoryBlock`, `UnmapMemoryBlock`, `FlushProcessDataCache` 84,
`InvalidateProcessDataCache` 85, `QueryMemory` 2) — no filesystem,
title, or FIRM syscall exists in it (filesystem access goes through
the `fs:USER` session, not a syscall).

**(1) Services / sessions used (source)**

| Call site | Service | Class |
|---|---|---|
| `srvInit()` main.c:385, `srvIsServiceRegistered`/`srvGetServiceHandle`/`svcCloseHandle` in `try_service_session()` L336–342, `srvReceiveNotification` L746 | `srv:` | USERLAND-SAFE |
| Session checks L388–398 (+ soc re-poll L670) for `gsp::Gpu`, `fs:USER`, `soc:U` — handle obtained and **closed immediately** (L342) | the three named services | USERLAND-SAFE |
| `gspInit()` L404; `GSPGPU_AcquireRight` L474, `GSPGPU_ReadHWRegs` L237, `GSPGPU_FlushDataCache`/`InvalidateDataCache` L324/560/589, `GX_DisplayTransfer` L310, `GSPGPU_ReleaseRight` L727, `gspExit()` (exit path) | `gsp::Gpu` | USERLAND-SAFE |
| `fsInit()` L416; `FSUSER_OpenArchive` L426, `FSUSER_CreateDirectory` L430, `FSUSER_OpenFile` L434/L452, `FSFILE_Read` L439, `FSFILE_Write` L105/L145, `FSFILE_SetSize` L455, closes (exit path) | `fs:USER` | SD-ONLY (archive below) |
| `svcGetSystemTick` L82/360, `svcSleepThread`, `svcQueryMemory` L544, `svcCloseHandle` L342 | raw svc (tick / sleep / memory **query** only) | USERLAND-SAFE |

No other service is named or called. In particular **no socket is
ever created**: there is no `socket`/`bind`/`send` call and no
`socInit` anywhere in the file (mechanical sweep) — `soc:U` is used
only as a session-grant timing probe whose handle is closed at once,
exactly as PROBE-IMPL.md claims.

**(2) File paths / archives**

- L426–427: `FSUSER_OpenArchive(&g_sdmc, ARCHIVE_SDMC,
  fsMakePath(PATH_EMPTY, ""))` — the **only** archive open in the
  file; no other `ARCHIVE_*` constant or archive ID appears.
- On that archive only: `"/3ds-capture"` (CreateDirectory, L430–431),
  `"/3ds-capture/config.txt"` (OpenFile `FS_OPEN_READ`, L434–436),
  `"/3ds-capture/capture.log"` (OpenFile `FS_OPEN_WRITE |
  FS_OPEN_CREATE`, L452–454). No other path string exists in the file.

**(3) Write operations and destinations**

| Write | Destination | Class |
|---|---|---|
| `FSFILE_Write` L105 (per-line) and L145 (ring flush), `FSFILE_SetSize(…, 0)` L455, all on the one log handle | `sdmc:/3ds-capture/capture.log` (via the SDMC archive) | SD-ONLY |
| `FSUSER_CreateDirectory` L430 | `sdmc:/3ds-capture/` | SD-ONLY |
| `GX_DisplayTransfer` L310–312: dest = `osConvertVirtToPhys(dst_linear)`, where `dst_linear` is the probe's own `linearAlloc`'d frame buffer (allocated L374, passed at every call site) | the probe's **own** RAM buffer | USERLAND-SAFE |
| `memcpy` L132 (log ring), L617 (64-byte direct **read** into a stack buffer — a read, gated on `svcQueryMemory` reporting the range mapped+readable in the probe's own address space, L544/L613) | own RAM / stack | USERLAND-SAFE |
| `linearAlloc`/`linearFree` L374–375, L646–655 | own linear heap | USERLAND-SAFE |

**Findings: none.** No NAND path string, no non-SDMC archive, no
write destination outside `sdmc:/` and the probe's own RAM.

**Verdict: CLEAN.**

### Tree 7 — `module-stream/` (streaming sysmodule, synthetic capture)

**Binary confirmation of STREAM-IMPL.md's permissions claims
(ctrtool, run this round against the shipped CXI):** Service access
exactly `srv:`, `fs:USER`, `soc:U`; **FS access
`0x0000000000008080`** — Direct SDMC + Direct SDMC (Write Only);
Accessible Savedata Ids: None; Savedata size 0; Arm9Capability:
UseDirectSdmc only; Allowed interrupts: none. `stream.rsf`
(ServiceAccessControl: the same three services; FileSystemAccess:
DirectSdmc + DirectSdmcWrite; `SaveDataSize: 0KB`) matches the built
exheader exactly. STREAM-IMPL.md's services/FS claims are
**accurate**. Syscall allowlist is the hello set plus
`CreateMemoryBlock`/`MapMemoryBlock`/`UnmapMemoryBlock` — again no
filesystem/title/FIRM syscall.

**(1) Services / sessions used (source, every call)**

| Call site | Service | Class |
|---|---|---|
| `srvInit()` main.c:267 (result only logged; the exit-notification watch in the supervise loop is a no-op stub, main.c:349–356) | `srv:` | USERLAND-SAFE |
| `fsInit()` main.c:268 — the session behind the newlib stdio device used by the two `fopen`s below | `fs:USER` | SD-ONLY |
| `socInit()` net.c:119 (into the static `soc_ctx` buffer), `socExit()` net.c:214; BSD sockets: TCP listener `socket/bind/listen/accept` net.c:128–176, `send` net.c:190, `recv` (discard) net.c:181; UDP discovery `socket/bind/recvfrom/sendto` (+ `connect`/`send` fallback) probe.c:47–102 | `soc:U` | USERLAND-SAFE |
| `svcGetSystemTick` main.c:34–36, `svcSleepThread` (all files) | raw svc (tick / sleep only) | USERLAND-SAFE |
| `threadCreate` main.c:316–318, `LightLock_*`/`LightEvent_*` | own-process threading (svc-backed, allowlisted) | USERLAND-SAFE |

No `gsp` call exists anywhere in this tree (capture is synthetic —
`capture_synth.c` generates patterns into caller RAM buffers and
opens nothing); no AM, NS, cfg, apt, hid, or any other service is
named or called in the source. (The CRT-level attempts common to all
three sysmodule builds are treated once, in §3 below.)

**(2) File paths**

- main.c:99: `fopen("sdmc:/3ds-capture/config.txt", "r")` — read only.
- main.c:273: `mkdir("sdmc:/3ds-capture", 0777)`.
- main.c:274: `fopen("sdmc:/3ds-capture/capture.log", "w")`.
These are the only path strings in the tree (sweep over all sources:
no other `fopen`/`open`, no `FSUSER_*`/`ARCHIVE_*` identifier at all —
filesystem reach is newlib stdio on the two `sdmc:/` paths above,
which the exheader's Direct-SDMC-only FS access confines to the SD
card in any case).

**(3) Write operations and destinations**

| Write | Destination | Class |
|---|---|---|
| `fwrite`/`fflush` main.c:77–79 via the single `log_file` handle; `fclose` main.c:379 | `sdmc:/3ds-capture/capture.log` | SD-ONLY |
| `mkdir` main.c:273 | `sdmc:/3ds-capture/` | SD-ONLY |
| `send()` net.c:190 (WCF2 packets from `tx_buf`), `sendto`/`send` probe.c:84/97 (fixed 12-byte discovery response, unicast to the prober only) | network sockets | USERLAND-SAFE |
| JPEG encode via `jslice_*` (encode.c:108–128) into `g.staging`; `capture_slice` writes into `g.slice_buf` (encode.c:112); ring/`memcpy` traffic in net.c:30–80 | the module's own static RAM buffers | USERLAND-SAFE (encoder file itself: Round 1 Tree 5, CLEAN, byte-identical here) |
| `crc32.c`: table build + checksum | own RAM | USERLAND-SAFE |

**Findings: none** (for the two Lane 11 self-reported deviations,
see §4 — both classified for safety relevance only, per brief).

**Verdict: CLEAN.**

### §3 — Round 1 OPEN ITEM 4-A: ANSWERED

Question: do the module binaries carry dead libctru service-name
strings like the buildchain hello's, would their exheaders grant
those sessions anyway, and can any libctru CRT/startup/init path
linked into these sysmodule builds attempt to open a session outside
`main()`'s explicit calls?

**(a) Dead strings: YES, in both module ELFs — a superset of the
hello's.** `strings` on `probe.elf` (file offsets) and
`3dscapture.elf` finds, beyond each tree's own granted names
(`srv:` probe 0x191FC / stream 0x55C04; `fs:USER` 0x19210 / 0x55C0C;
`soc:U` 0x19218 / 0x55C20; probe also `gsp::Gpu` 0x19204):
`APT:S` (0x19C74 / 0x55C60), `APT:A` (0x19C7C / 0x55C68), `APT:U`
(0x19C84 / 0x55C70), `hid:USER` (0x19C8C / 0x55C78), `hid:SPVR`
(0x19C98 / 0x55C84), `ptm:sysm` (0x19C3C / 0x55C34), plus linked
`aptInit`/`hidInit`/`irrstInit`/`ptmSysmInit` code and the same
`aptChainload*` data symbols Round 1 noted in the hello.

**(b) Exheader grant: NO.** Neither module exheader (ctrtool dumps
above) grants APT, hid, or ptm sessions — service access is exactly
the lists in Trees 6–7. Any open of those names is denied by srv /
the kernel ACL under these exheaders, the same backstop Round 1
recorded for the hello.

**(c) CRT/startup attempts: YES — this is the substantive answer,
and it applies to the hello too.** Both module builds (and, on
re-inspection this round, `hello.elf`) link with
`-specs=3dsx.specs` against the same libctru, and their startup is
identical in shape: `_start` → `startup` → `initSystem`, which calls
(instruction-verified by disassembly — probe ELF addresses;
`3dscapture.elf` and `hello.elf` show the same call sequence at
their own addresses):

1. `__libctru_init` (probe 0x1061EC) — `__sync_init`,
   `__system_initSyscalls`, `__system_allocateHeaps`,
   `__system_initArgv` only; **no service opens**.
2. `__appInit` (probe 0x106210) — **unconditionally**, before
   `__libc_init_array` and before `main()`. `__appInit` (probe
   0x106C7C) is libctru's default weak implementation and calls, in
   order: `srvInit()`; **`aptInit()`**; **`hidInit()`**; `fsInit()`;
   `archiveMountSdmc()`; then the weak `userAppInit` hook if present
   (absent in all three builds). Its `.init_array` is a single
   `frame_dummy` entry in both module ELFs — no C++ constructors, no
   other pre-main hooks.
3. `__libc_init_array` (probe 0x106214) — libc/newlib initialisation
   only.

What those `__appInit` calls actually attempt, from the disassembly:

- `aptInit` → `aptSendCommand` (probe 0x1089A8), which loops over
  the APT name table calling `srvGetServiceHandleDirect` for
  **`APT:S`, then `APT:A`, then `APT:U`** until one succeeds. Under
  both module exheaders (and the hello's) all three are **denied**;
  `aptInit` then returns an error (its failure branch exits before
  any command is sent on a handle) and `__appInit` ignores the
  result. `ptmSysmInit` (`ptm:sysm`) is reachable only via
  `__ctru_speedup_config` ← `aptWaitForWakeUp`, i.e. only on
  `aptInit`'s success path — **not reached** at startup in these
  builds.
- `hidInit` (probe 0x109B98) calls `srvGetServiceHandle` with
  **`hid:USER`** (literal 0x118C8C) and, in its IRRST branch,
  **`hid:SPVR`** (0x118C98). Both **denied** under both exheaders;
  the failure is ignored by `__appInit`.
- `fsInit` → `fs:USER`: **granted** in both module builds, so this
  CRT session succeeds (it is the same session `main()` then
  refcounts with its own `fsInit()` call); in the hello it is
  denied (hello grants `srv:` only). `archiveMountSdmc()` then
  mounts the SDMC archive for newlib stdio — in the module builds
  this is precisely how the stream tree's `sdmc:/` `fopen`s work;
  the archive mounted is SDMC only.

**Safety consequence: none for §0.** The pre-`main()` attempts
outside the RSFs' service lists (APT:S/A/U, hid:USER, hid:SPVR) are
denied by the exheader ACL and cannot become sessions, let alone
NAND paths; the one extra session that does open pre-`main()`
(`fs:USER` + SDMC mount) is granted by both module exheaders and is
SD-only. This **closes 4-A as answered, not as a violation** — but
it corrects the picture Round 1 left: the strings are not wholly
dead. Any future sysmodule built on this chain will make the same
denied APT/hid attempts before `main()`, and a future exheader that
ever *granted* APT or hid would silently activate this CRT path —
that grant decision is where the control point sits.

*Residual, stated precisely:* the denial itself is srv/kernel ACL
behaviour, established from the exheader contents + the disassembled
attempt/failure handling, not from running the modules (neither has
been run anywhere; Azahar cannot host sysmodules). Nothing else
about 4-A remains unanswerable from the binaries.

### §4 — Lane 11's two self-reported deviations, safety relevance only

- Discovery responder without PROTOCOL §6.1's 50 ms per-source rate
  limit (STREAM-IMPL.md deviation 5; `probe.c` `probe_poll` drains
  and answers every valid probe): **no §0 safety relevance** — the
  responder writes nothing to any storage; the exposure is network
  behaviour under probe flooding only.
- `enc_ms_avg` reported as 0 in STATS (STREAM-IMPL.md deviation 6;
  main.c:364, the literal `enc_ms_avg=0` in the STATS format):
  **no §0 safety relevance** — a telemetry-accuracy defect in an
  SD-card log line; no service, path, or write destination is
  affected.

### Round 2 — cross-cutting hunt results

Swept explicitly across both trees, per the §0 hunt list:

- **NAND path strings** (`nand`, `ctrnand`, `twlnand`, `firm0/1`,
  `boot9strap`): **none** in any audited source file; occurrences of
  "NAND" are comments asserting its absence (probe `main.c:15`,
  `probe.h:24`).
- **fs archive IDs other than SDMC:** **none** — probe opens
  `ARCHIVE_SDMC` only (main.c:426); stream names no archive at all.
- **AM / title services, NS, FIRM/boot operations:** **none** in
  source; neither exheader grants any such service, and neither
  syscall allowlist contains a title/FIRM operation.
- **Write destination outside `sdmc:/`:** **none** — storage writes
  land only on `sdmc:/3ds-capture/capture.log` (both trees) plus the
  `sdmc:/3ds-capture/` directory creation; all other writes are to
  own RAM buffers, own linear heap, or network sockets.
- **Services beyond the exheader lists:** none in source; the
  CRT-level pre-`main()` attempts (APT/hid) are answered in §3 —
  attempted, denied by the exheaders, no NAND consequence.

### Round 2 — signed verdict block

```
Auditor:        Lane 19 — §0 code audit, Round 2 (this lane)
Date:           2026-12-11
Scope:          Round 2 — module-probe/ (source/main.c, probe.rsf,
                built probe.cxi sha256 f2b9ccc6…), module-stream/
                (full source tree, stream.rsf, built 3dscapture.cxi
                sha256 2717ef31…); Round 1 open item 4-A.
Method:         Full read of every source file in both trees +
                mechanical sweeps for services/svc calls, file
                paths, write operations, NAND/archive/AM/FIRM
                identifiers; RSFs checked against PROBE-IMPL.md §3
                and STREAM-IMPL.md and independently against both
                built CXIs via the vendored ctrtool (run this
                round, hashes re-verified); 4-A answered from ELF
                string dumps, symbol tables, .init_array contents,
                and disassembly of _start/initSystem/__appInit/
                aptInit/aptSendCommand/hidInit/fsInit in both
                module ELFs (hello.elf re-inspected for comparison).
Verdicts:       module-probe/    CLEAN
                module-stream/   CLEAN
Flagged items:  none in either tree.
Open items:     4-A ANSWERED and closed (see §3): both module
                binaries — and the Round 1 hello — carry the dead
                APT/hid/ptm strings; their exheaders do NOT grant
                those sessions; but libctru's default __appInit,
                called unconditionally by initSystem before main(),
                DOES attempt APT:S/A/U and hid:USER/hid:SPVR opens
                at startup in all three builds. All are denied under
                the shipped exheaders and cannot become NAND paths;
                the only pre-main session that opens is fs:USER +
                SDMC mount, granted and SD-only. Recorded as the
                standing control point for any future exheader grant.
Lane 11 deviations (safety only): discovery rate limit — no §0
                safety relevance; enc_ms_avg=0 — no §0 safety
                relevance.
```

