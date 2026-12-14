# PROBE2-IMPL.md — Lane s3-probe2: The Path-Battery Probe

**Status: BUILT + structurally verified on PC. NOT run on any console.**
Date: 2026-12-11. Lane home: `~/workspace/3ds-capture/lanes/s3-probe2/`
Source tree: `module-probe2/` (one codebase, two vehicles, three artifacts).

## 1. What was built

| Artifact | Vehicle | Size | SHA-256 |
|---|---|---|---|
| `probe2.3dsx` | (A) ordinary homebrew app, Homebrew Launcher; log `sdmc:/3ds-capture/app-probe.log` | 111,288 B | `af409f8883d2d9a06c20e0e25ac76287ab34f43dd7dce63ba0f48a3a785d5642` |
| `probe2-baseline.cxi` | (B) CXI sysmodule, baseline RSF; log `sdmc:/3ds-capture/capture.log` | 117,760 B | `67036726094ba9bdb1cdac3c5e3ab74106fb1209100f5289199a6f17c93ccda4` |
| `probe2-mapping.cxi` | (B) CXI sysmodule, mapping RSF (see §4) | 117,760 B | `be26d59c025a638ee16c820b1666c245b64e4530800627b5371027b59dbfa05f` |

Both CXIs: program ID `00040130000caa01` (same as the existing probe —
they replace it on the card, never coexist), product `CTR-CAPT-PROBE`,
`verify_cxi.py` **PASS** on both (NCCH magic, content size == file size,
exheader SHA-256, text at 0x00100000; text 0x16E88 / ro 0x2190 / data
0x1D70 / bss 0x60A0, stack 0x8000, Memory Type BASE, runnable on sleep).
Build: `./build.sh` in `module-probe2/` (vendored makerom/ctrtool copied
from `module-probe/tools/` + installed devkitPro). **Zero warnings** on a
clean rebuild of all three artifacts.

Source hashes: `source/main.c` `d4c5ad57f7e25a82ee0f3838324781dc1fcbdd1020310ae1cd62a1618d0102b7`
· `source/backdoor.s` `7b86470351ed7c7413b6bf9249797b4039fdc11a3418b8be727dee2645851b16`
· `probe2.rsf` `03e898a4d6f2f11191fca0b7e41c345d5cfc82599717da89615de5dcbb9269d3`
(= the original probe's RSF, **byte-identical**)
· `probe2-map.rsf` `d092af1373615679fc78092c9c1f7e36324def0ba3fcbc38540b88782bb700d5`.

ctrtool dumps: `probe2-baseline-ctrtool.txt`, `probe2-mapping-ctrtool.txt`
in this folder; the raw diff is `exheader-diff-baseline-vs-mapping.txt`.

## 2. Battery → code → log-line map

All code in `module-probe2/source/main.c` (+ `backdoor.s` stub).
Inherited from the existing probe, unchanged in discipline: RAM log ring
flushed to SD the moment fs is up, then write-through with a flush per
line (a hang/fault self-localises to the last TRY line); config parsed
from `sdmc:/3ds-capture/config.txt` (SD only); FNV-1a-64 checksums;
`probe_paths=` config key restricts the battery (tokens `V1`..`V9`,
comma/space separated; absent/empty/`all` = all steps; effective set
logged as `3DSCAP PROBE2 paths=… source=config|default-all`). V0 always
runs. The base dialect (`BOOT`, `CONFIG`, `MEM`, `SVC`, `FB`,
`fb-sanity`, `FB read`, `liveness`, `mempool`, `NET`, `PROBE VERDICT`,
`SELFTEST`, all `DSP` lines) is emitted verbatim so
`lanes/s2-hwcards/parse_capture_log.py` still reads it — verified: the
parser's own selftest passes (27 checks) and a synthetic probe-2 log
parses to the correct O3 + C1 triage branches (§5 lists the new lines
the parser does not yet know).

| Step | Implementation | Key log lines |
|---|---|---|
| Setup | `srvInit`; session census for `gsp::Gpu`/`fs:USER`/`soc:U` via registration-check + open/close (**no `gspInit` anywhere** — see §6); `fsInit`; SDMC open (only archive ever opened); config read; log create/truncate; ring flush | `BOOT build=probe-2 … vehicle=<app-3dsx\|cxi-sysmodule>`; `SVC …` ×4; second `CONFIG source=sd\|defaults` |
| **V0** fingerprint | `osGetKernelVersion()`, `osGetMemRegionSize()` ×3, tick | `PROBE2 try=fingerprint step=V0`; `PROBE2 fingerprint vehicle=… build=probe-2 kernel=0x… mem_app/sys/base=… tick_ms=…` |
| **V1** census | `census_va()`: `svcQueryMemory` on VAs **in our own space** — bit-31 register VA `0x90400468`, static VA `0x1F000000`; the bit-31 VRAM VA is censused as a V1 supplement inside V2, once the PA is known | `PROBE2 try=census va=… label=bit31-regs\|static-vram\|bit31-vram`; `PROBE2 census va=… mapped=… readable=… state=… perm=… result=… code=…` |
| **V2** bit-31 regs | `win_reg()`: volatile **reads** at `PA\|0x80000000` for top A0/A1/right-A0/A1/SEL/FMT/STRIDE + bottom A0/A1/SEL (offsets cross-checked ROSALINA.md = NTR.md); per-screen SEL picks the live buffer; then the original Step-3 sanity (nonzero/align/range/stable-100 ms/coherent) | `PROBE2 try=bit31-regs step=V2`; `FB top phys=… bottom phys=… result=ADDR_OK`; `PROBE2 bit31-regs top_a0=… …`; `PROBE fb-sanity …`; `PROBE2 frame-geometry … frame_bytes=…` (stride×400, format-derived fallback) |
| **V3** bit-31 pixels | Only if V1 supplement says the bit-31 VRAM VA is mapped **and** V2 sane. `window_pixel_read()`: 64 B read + checksum, full-frame streaming checksum + nonzero count, 500 ms liveness re-read | `PROBE2 try=pixel-read method=bit31 …`; `PROBE2 pixel-read … bytes=64 …`; `FB read method=bit31 …`; `PROBE liveness …` |
| **V4** static window | Only if V1 says `0x1F000000` mapped, V2 sane, and the FB PA is in VRAM. Same reads at `0x1F000000+(pa−0x18000000)` | same shapes, `method=static-window` |
| **V5** gsp no-right | Raw session via `srvGetServiceHandle` (registration-guarded). `raw_import_capture()` = raw IPC cmd `0x00180000`; returned top VA cross-checked against V2's PA (VRAM-window and BASE-linear translations). `raw_read_hwregs()` = raw IPC cmd `0x00040080` at offset `0x400468`, no right held — its result code is the evidence | `PROBE2 try=gsp-session step=V5` / `gsp-session result=…`; `PROBE2 gsp-info result=… top_fb0=… …`; `PROBE2 gsp-info-xcheck … match=yes\|no`; `PROBE2 readhwregs-noright result=… code=… value=…` |
| **V6** GX fixed | `raw_try_acquire_right()` = raw IPC cmd `0x00150002` (non-blocking; failure → log + SKIP, never blocks). If acquired: relay queue via raw IPC `0x00130042`, shared mem via `svcMapMemoryBlock`, GX DisplayTransfer cmd 3 submitted by hand (`gx_submit()`, LDREX/STREX header discipline mirroring libctru) with **virtual** addresses — source = working window VA (see deviation D2), destination = the linear buffer's own VA (no `osConvertVirtToPhys` anywhere); 2 s budget (event waits + queue-drain poll); cache invalidate via SVC; `raw_release_right()` (cmd `0x00170000`) immediately after | `PROBE2 try-acquire-right result=… code=…`; `PROBE try=gx-transfer src=<VA> …` (base dialect); `FB read method=gx-transfer …`; `PROBE2 gx-transfer src_kind=… src_va=… dst_va=…`; `PROBE2 release-right …` |
| **V7** DSP | The Package #4 audio step folded in **unchanged** (code copied verbatim from `lanes/s2-audioprobe/module-probe-audio`, incl. its 50 ms + 60 s read sets and its own `DSP VERDICT`) | all `3DSCAP DSP …` lines, unchanged |
| **V8** secondaries | Inherited: mempool (64 KiB × ≤24 linearAlloc) + soc session-grant polling (30 × 500 ms, measurement only, no `socInit`/socket) | `PROBE mempool …`; `NET state=WAIT_SOC …` |
| **V9** backdoor | **APP vehicle only** (`#ifdef VEHICLE_APP`; CXI logs SKIPPED and never attempts it). Flushed `POINT OF NO RETURN` line, then `svcCustomBackdoor(bd_copy_kernel, &args)` (stub in `backdoor.s`, SVC 0x80, Rosalina convention: kernel body receives the args pointer). Kernel body = self-contained volatile byte-copy loop, **no external calls**; source = `KERNPA2VA(pa)` (offset `0xC0000000`, or `0xD0000000` if kernel minor < 44, per Rosalina draw.c); 64 B; checksum compared with V3/V4's first-64 when available | `PROBE2 POINT OF NO RETURN step=V9 …`; `PROBE2 backdoor-args src_pa=… src_kva=… comparative=yes\|no`; `PROBE2 backdoor result=OK checksum=… match_window64=…` |
| Verdicts | Per-path `PATH` lines, then the base-dialect verdict pair (extended mapping in §3) | `PATH name=… result=… reason=…` ×6; `PROBE VERDICT … outcome=O<n>`; `SELFTEST …` |

After the verdicts: the app vehicle exits (returns from `main`); the CXI
vehicle parks inert on the srv exit notification, as the original probe
did (deviation D4).

## 3. Verdict mapping (extension, not replacement)

`PATH` results: `WORKS` (attempt succeeded with live/nonzero evidence),
`DENIED` (attempt ran and was refused/failed, or produced an all-zero
frame), `FAULTED` (GX queue timeout; backdoor returned with its done
flag clear), `SKIPPED` (gate unmet / step excluded by `probe_paths` /
vehicle), each with a `reason=` token naming the gate or failure.

`PROBE VERDICT fb_access=` is `gx-transfer` if V6 worked, else `direct`
if any of V3/V4/V9 produced pixels, else `none`. `outcome=`: O1 nothing
at the access layer worked (no sane regs, no gsp-info, no pixels) · O2
addresses unobtainable (sanity failed) · O3 GX path works · O4 direct
read works (bit-31 / static / backdoor) · O5 addresses known, no read
path works. `SELFTEST` overlays follow the original rules: mempool
floor failure → `INERT`/`O6-mempool-floor`; no pixel path → `INERT`/`O<n>`;
soc never granted → `DEGRADED`/`O7-soc-never-granted`; else `PASS`/`O<n>`.

## 4. The two CXI exheaders — the diff

Full raw diff: `exheader-diff-baseline-vs-mapping.txt` (42 lines).
Substance, complete:

- **Signatures and hashes only**, plus exactly one capability line:
  the mapping CXI's exheader adds
  **`StaticMapping: 0x1F000000-0x1F5FFFFF:r`** (ctrtool's decoding of the
  Map-static-range kernel-capability descriptor, read-only bit set).
- Everything else is identical between the two CXIs: program ID,
  services (`srv:`, `gsp::Gpu`, `fs:USER`, `soc:U` — in that order),
  FS access `0x8080` (Direct SDMC only), SVC list, kernel flags,
  resource-limit category, code segment sizes.
- Baseline vs the **original probe's** exheader: likewise only
  signature/hash/code-size lines differ (code text 0x177A0 → 0x16E88,
  ro 0x15E0 → 0x2190, bss 0x6088 → 0x60A0); the baseline RSF file is
  byte-identical to the original probe's RSF (hash in §1).

**RSF syntax note:** makerom v0.19 accepted
`MemoryMapping: - 0x1F000000 - 0x1F5FFFFF:r` directly and produced the
read-only static descriptor above — no exheader post-processing route
was needed. (Rosalina's cached-RW spelling omits the `:r`; GRANTS.md's
homebrew convention with `:r` is what this build uses, as specified.)

## 5. New log lines (for the triage-parser update)

The base dialect is unchanged. New lines, all under the `3DSCAP PROBE2`
prefix except `PATH` (the current parser files `PROBE2` lines under
`probe_events` and reports `PATH` lines as unparsed — both harmless;
formats below are the contract for the update):

```
3DSCAP PROBE2 paths=<V-list> source=<config|default-all>
3DSCAP PROBE2 try=fingerprint step=V0
3DSCAP PROBE2 fingerprint vehicle=<v> build=probe-2 kernel=0x<8> mem_app=<n> mem_sys=<n> mem_base=<n> tick_ms=<n>
3DSCAP PROBE2 try=census va=0x<8> label=<bit31-regs|static-vram|bit31-vram>
3DSCAP PROBE2 census va=0x<8> label=<l> mapped=<yes|no> readable=<yes|no> state=<n> perm=<n> result=<OK|FAIL> code=0x<8>
3DSCAP PROBE2 try=census-all step=V1            (+ census-all result=SKIPPED reason=probe_paths)
3DSCAP PROBE2 try=bit31-regs step=V2 va=0x<8>   (+ bit31-regs result=SKIPPED reason=probe_paths)
3DSCAP PROBE2 bit31-regs top_a0=0x<8> top_a1=0x<8> top_sel=0x<8> format=0x<8> stride=<n> bot_a0=0x<8> bot_a1=0x<8> bot_sel=0x<8>
3DSCAP PROBE2 frame-geometry format=0x<8> stride=<n> frame_bytes=<n>
3DSCAP PROBE2 try=pixel-read method=<bit31|static-window> va=0x<8> bytes=<64|n>
3DSCAP PROBE2 pixel-read method=<m> bytes=64 result=OK checksum=0x<16> nonzero_bytes=<n>
3DSCAP PROBE2 pixel-read method=<m> result=SKIPPED reason=<no-valid-address|census-not-mapped|fb-not-in-vram>
3DSCAP PROBE2 try=gsp-session step=V5
3DSCAP PROBE2 gsp-session result=<OK|FAIL> code=0x<8>
3DSCAP PROBE2 try=gsp-info method=import-capture step=V5
3DSCAP PROBE2 gsp-info result=<OK|FAIL> code=0x<8> top_fb0=0x<8> top_fb1=0x<8> top_format=<n> top_stride=<n> bot_fb0=0x<8> bot_fb1=0x<8> bot_format=<n> bot_stride=<n>
3DSCAP PROBE2 gsp-info-xcheck top_va=0x<8> derived_pa=0x<8> v2_pa=0x<8> match=<yes|no>
3DSCAP PROBE2 gsp-info result=SKIPPED reason=no-session
3DSCAP PROBE2 try=readhwregs-noright step=V5 offset=0x400468
3DSCAP PROBE2 readhwregs-noright result=<OK|FAIL> code=0x<8> value=0x<8>
3DSCAP PROBE2 try=try-acquire-right step=V6
3DSCAP PROBE2 try-acquire-right result=<OK|FAIL> code=0x<8>
3DSCAP PROBE2 gx-transfer result=SKIPPED reason=<no-session|no-valid-address|right-unavailable>
3DSCAP PROBE2 gx-transfer src_kind=<static-window|bit31-window|formula-vram|formula-fcram-linear> src_va=0x<8> dst_va=0x<8>
3DSCAP PROBE2 release-right result=<OK|FAIL> code=0x<8>
3DSCAP PROBE2 secondaries result=SKIPPED reason=probe_paths
3DSCAP PROBE2 try=backdoor step=V9
3DSCAP PROBE2 POINT OF NO RETURN step=V9 method=svcCustomBackdoor svc=0x80
3DSCAP PROBE2 backdoor-args src_pa=0x<8> src_kva=0x<8> bytes=64 comparative=<yes|no>
3DSCAP PROBE2 backdoor result=OK checksum=0x<16> nonzero_bytes=<n> match_window64=<yes|no|na>
3DSCAP PROBE2 backdoor result=<SKIPPED reason=no-valid-address|FAIL reason=done-flag-clear>
3DSCAP PROBE2 backdoor result=SKIPPED reason=cxi-vehicle-not-attempted   (CXI vehicle only)
3DSCAP PATH name=<bit31-regs|bit31-pixels|static-window|gsp-info|gx-transfer|backdoor> result=<WORKS|DENIED|FAULTED|SKIPPED> reason=<token>
```
Also: `BOOT` gains a trailing `vehicle=` field (parser regex is
unanchored — verified compatible), and a `DSP VERDICT tap=SKIPPED
branch=not-run reason=probe_paths` line appears only when V7 is
excluded by `probe_paths`.

## 6. §0 discipline — audit evidence

- **No `gspInit` call**: source contains the name only in comments
  explaining its absence. In the CXI ELF, libctru's `.text.gspInit`
  section is garbage-collected to size 0 (link map); `gspgpu.o` is
  present in the link only because libctru's own `apt.o` references
  `GSPGPU_SetLcdForceBlack` (the standard `__appInit`/`appExit` chain,
  same as the original probe) — no project code calls any `GSPGPU_*`
  wrapper; all GSP work is raw IPC on our own handle.
- **Window is read-only in code**: every bit-31/static-window access is
  through `const volatile` pointers used only as read sources
  (`win_reg()`, `window_pixel_read()`, DSP step's `memcpy` sources).
  There is no assignment, `memset`, or `memcpy` destination at any
  window VA. The only writes to foreign-looking addresses are the GX
  command written into **our own** mapped relay-queue shared memory
  and the backdoor's destination, which is our own stack/static buffer.
- **SD only**: the sole archive opened is `ARCHIVE_SDMC`; the only file
  writes are the vehicle's log (the config file is opened read-only).
  Binary string scan of both CXIs: no `nand`/`ctrnand`/`twl` strings.
  Exheader FS access `0x8080` = Direct SDMC only (both variants).
- **Backdoor containment**: `svcCustomBackdoor`/`bd_copy_kernel` exist
  only in the app build (`#ifdef VEHICLE_APP`); in the CXI ELF the stub
  section is garbage-collected out entirely (symbol absent from
  `arm-none-eabi-nm` output) and the CXI logs the step as SKIPPED.

## 7. Deviations from the task spec (named, with reasons)

- **D1 — V1 census order.** The bit-31 VRAM VA cannot be censused in
  V1 proper because the framebuffer PA is only learned in V2. It is
  censused as a V1 supplement immediately after V2's sanity pass,
  with the same line formats and `label=bit31-vram`. No other step
  moves.
- **D2 — V6 source-VA preference.** When both V3 and V4 worked, the GX
  source is the **static-window VA (V4)**, not the bit-31 VA: per
  GRANTS.md §1.3, GSP translates GX parameters as VAs in the standard
  linear/QTM/VRAM ranges and falls back to PA 0 otherwise, so the
  bit-31 VA (`0x9xxxxxxx`) cannot be translated by GSP and would
  manufacture a false negative for the transfer itself. The bit-31 VA
  is used only if V4 did not work (and the formula translation if
  neither did); the choice is logged (`src_kind=`). Destination is the
  linear buffer's VA exactly as specified.
- **D3 — V2 is not gated on V1.** The census is advisory for V2 (the
  register read is the decisive test of the window, and QueryMemory
  semantics for k11-extension supersections are themselves unproven —
  NTR.md §5.1). V3/V4 are gated on the census exactly as specified.
  If the window is absent, the V2 TRY line is where the log stops —
  the probe's established evidence model.
- **D4 — CXI park loop simplified.** The original probe's Step-7
  re-validation loop (10 s register re-reads via ReadHWRegs) is not
  carried over: it depended on the `gspInit` path this build removes
  on purpose. The CXI vehicle parks inert on the srv exit
  notification only. The app vehicle exits after the verdicts.
- **D5 — GX completion evidence.** Completion is judged by the relay
  queue draining (total-commands byte returning to 0) with the relay
  event as wakeup, inside the 2 s budget — not by decoding the
  interrupt queue. A drained queue + nonzero destination checksum is
  the logged evidence; a non-drained queue is `FAULTED/queue-timeout`.

## 8. Not implemented / blockers

None. Every battery step V0–V9 is implemented as specified (with the
deviations in §7). The mapping RSF variant was expressible in makerom's
RSF directly (§4), so the alternate exheader route GRANTS.md names was
not needed. Nothing was run on a console; both CXIs and the .3dsx are
build-verified only (structure, exheaders, symbols, string scans,
parser compatibility) — the hardware runs are Nate's, dev unit first,
per DESIGN.md §0.6.
