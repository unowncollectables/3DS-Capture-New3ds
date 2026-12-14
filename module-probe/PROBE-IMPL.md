# PROBE-IMPL.md — Lane 10: Phase 1 Probe Module, Implementation Record

**Status: BUILT + structurally verified on PC. NOT run anywhere.**
Azahar cannot host sysmodules; the hardware run is Nate's, on the
Mario-edition dev unit only (DESIGN.md §0.6). Nothing in this file
claims the probe works on hardware — it claims the CXI is built, its
exheader says exactly what §3 below says, and the code implements the
PROBE-PLAN sequence as mapped in §2.

Date: 2026-12-11. Lane home: `~/workspace/3ds-capture/module-probe/`

---

## 1. The artifact

| | |
|---|---|
| File | `~/workspace/3ds-capture/module-probe/probe.cxi` |
| Size | **117,760 bytes** (230 media units × 0x200) |
| SHA-256 | `f2b9ccc64dd28fc3be477836304fd928af7fb4ebc200b760241a14ba74654d05` |
| Program ID | `00040130000caa01` (system-module range, UniqueId `0xCAA`, version 1 — probe-local ID, see deviation D7) |
| Product code | `CTR-CAPT-PROBE` |
| Source | `source/main.c` (single file), `probe.rsf`, chain copied from `lanes/buildchain/` (Makefile/build.sh/tools/ as-is; Makefile changed only in TARGET name + RSF filename) |
| Build | `./build.sh clean && ./build.sh` — zero compiler warnings |

**Structural verification (both, on the shipped file):**

- `tools/ctrtool probe.cxi` (v1.3.0, vendored): full dump saved as
  `ctrtool-dump.txt` alongside this file. NCCH content size 0x1CC00 ==
  file size; ExeFS single `.code`; Memory Type **BASE**; Runnable on
  sleep **YES**; handle table 0x40; stack 0x8000.
- `python3 verify_cxi.py probe.cxi`: **PASS** — NCCH magic ✓, content
  size == file size ✓, exheader SHA-256 == NCCH header hash ✓, text
  loads at 0x00100000 ✓ (text 0x177A0 / 24 pages, ro 0x15E0, data
  0x1D70, BSS 0x6088).

## 2. PROBE-PLAN attempt → code → log lines

All code is in `source/main.c`. Log format per ARCHITECTURE.md §6;
every attempt emits its TRY line before running and its result line
after, and (once fs is up) every line is written through to
`sdmc:/3ds-capture/capture.log` with a flush, so a hang self-localises
to the last TRY line with no result.

| Plan step | Implementation | Log lines emitted |
|---|---|---|
| **Step 0** baseline | `main()` start: `g_t0_tick = svcGetSystemTick()`; BOOT + CONFIG(defaults) into the RAM log ring; `linearAlloc` of the frame + slice buffers | `3DSCAP BOOT build=probe-1 proto=WCF2 log=on`; `3DSCAP CONFIG source=defaults port=39733 fps_cap=30 quality=75 screens=top discovery=on`; `3DSCAP MEM requested=217600 allocated=<n> result=OK\|FAIL failed_row=<none\|frame\|slice>` |
| **Step 1** service grants, declared order | `log_svc()` × 4 in RSF order: `srvInit()` for `srv:`; `try_service_session()` (registration check + `srvGetServiceHandle` + close) for `gsp::Gpu`, `fs:USER`, `soc:U`. Then functional inits `gspInit()` / `fsInit()`, each failure logged as `svc-init`. Then SD bring-up: `FSUSER_OpenArchive(ARCHIVE_SDMC)` — the only archive ever opened — `CreateDirectory("/3ds-capture")`, config read + re-logged CONFIG with `source=sd\|defaults`, log file create+truncate, ring flush | `3DSCAP PROBE try=svc name=<s>` + `3DSCAP SVC name=<s> result=GRANTED\|DENIED code=0x<8hex>` × 4; optional `3DSCAP PROBE svc-init …`; second `3DSCAP CONFIG source=…` |
| **Step 2** GPU right + register read | `GSPGPU_AcquireRight(0)` (logged; failure does not skip the read — the read's own result is the evidence), then `read_fb_regs()`: per-register `GSPGPU_ReadHWRegs` (byte-size semantics confirmed against the installed libctru binary) over PDC0/PDC1: +0x68/+0x6C (FB A), +0x94/+0x98 (FB B), +0x78 (select — picks the displayed buffer of each pair), +0x70 (format), +0x90 (stride). Register offsets relative to 0x1EB00000 per 3dbrew GPU/External Registers: PDC0 base 0x400400, PDC1 base 0x400500. If no gsp session: SKIPPED line, probe continues to Steps 5–6 exactly as the plan orders | `try=gpu-right` / `gpu-right result=…`; `3DSCAP PROBE try=fb-addr method=readhwregs`; `3DSCAP FB top phys=0x… bottom phys=0x… result=ADDR_OK\|ADDR_FAIL\|SKIPPED reason=no-session code=0x…`; plus `fb-regs top_right phys=… format=… stride=…` |
| **Step 3** address sanity | Checks in plan order on top/bottom (+top-right where nonzero): nonzero → align (8-byte) → range (VRAM 0x18000000–0x18600000 or FCRAM 0x20000000–0x30000000) → stable (re-read after 100 ms, must agree) → coherent (top ≠ bottom, top-right ≠ bottom). A failed address is treated as no address: Steps 4a–4d do not run | `3DSCAP PROBE fb-sanity checks=nonzero,align,range,stable,coherent result=PASS\|FAIL failed=<check\|none>` |
| **Step 4a** memory-map query | `svcQueryMemory` per address (top, top-right, bottom); mapped = state ≠ FREE, readable = perm & MEMPERM_READ. Pure query, touches nothing | `3DSCAP PROBE try=querymem phys=0x… screen=<top\|top_right\|bottom> mapped=<yes\|no> readable=<yes\|no> result=OK\|FAIL` |
| **Step 4b** GX display transfer | `gx_transfer_top()`: `GX_DisplayTransfer` (physical addresses both sides — source = register phys, dest = `osConvertVirtToPhys(frame_buf)`), stored-orientation dims 240×400, source format decoded from the format register, **output format RGB565** so any source format lands in exactly 192,000 B; bound to a `gxCmdQueue` so completion wait has a real 2 s timeout; `GSPGPU_InvalidateDataCache` after completion; FNV-1a-64 checksum + nonzero count over **our own** buffer | `3DSCAP PROBE try=gx-transfer src=0x… bytes=192000 result=OK\|FAIL\|TIMEOUT code=0x…`; `3DSCAP FB read method=gx-transfer result=OK\|FAIL checksum=0x<16hex> nonzero_bytes=<n>` |
| **Step 4c** liveness | Sleep 500 ms, repeat 4b into the **same** buffer (deviation D2), compare checksums | `3DSCAP PROBE liveness result=CHANGED\|UNCHANGED\|UNPROVEN checksum1=0x… checksum2=0x…` (UNCHANGED is logged as UNCHANGED; the plan's `liveness=UNPROVEN` wording applies when a side is empty/failed — see D5) |
| **Step 4d** direct read | **Only** if 4a said top is mapped+readable: `memcpy` 64 bytes, checksum, compare vs the GX buffer's first 64 bytes (`match_gx64=yes\|no\|na` — indicative only, see D6). Otherwise not attempted, per plan | `3DSCAP PROBE try=direct-read result=OK checksum=0x…` or `… result=SKIPPED reason=querymem-negative …` |
| **Step 5** memory pool | `linearAlloc` 64 KiB blocks, held, until failure or 24 blocks (1.5 MiB ceiling); all freed after logging (probe buffers stay held) | `3DSCAP PROBE mempool max_contiguous=<65536\|0> total_held=<n> ceiling_reached=<yes\|no>` |
| **Step 6** soc timing | First attempt already logged in Step 1; if ungranted, poll `try_service_session("soc:U")` every 500 ms × 30. **No `socInit`, no socket, no listener, no traffic** — session-grant measurement only (deviation D3) | `3DSCAP NET state=WAIT_SOC t_soc_ready=<<ms>\|pending> t_iface_up=pending` |
| **Step 7** re-validation | Park loop: 10 s cadence (1 s sleeps interleaved with `srvReceiveNotification`, exit on 0x100), register re-read only, line emitted **only on change**; on a change, one GX transfer is re-run and a liveness line logged with `source=recheck` (plan §4c note: a title launch guarantees change) | `3DSCAP PROBE fb-recheck t=<ms> top phys=0x… changed=yes` (change only); optional recheck `liveness` line |
| **Step 8** verdict + park | Outcome computed from the evidence exactly per the decision tree (see §4); module then parks in the Step 7 loop — no timers besides the sleep cadence, no sockets, no retries, never calls an exit path except on the srv 0x100 notification | `3DSCAP PROBE VERDICT fb_access=<gx-transfer\|direct\|none> mem_ok=<yes\|no> soc_ms=<n\|-1> outcome=O<n>`; `3DSCAP SELFTEST result=PASS\|DEGRADED\|INERT reason=<token>` |

**Footprint accounting (plan §1 cap 256 KiB):** frame buffer 192,000
(linear) + slice buffer 25,600 (linear) + log ring 8,192 (BSS) +
config buffer 4,096 (BSS) + line scratch 512 (BSS) = **230,400 B <
262,144 B cap**. The slice buffer is allocated and held for the whole
run (it is the product's slice size, so its grant is part of the §5.3
evidence) but is not otherwise used by the probe's attempts.

## 3. Exheader as built (for the code-audit lane — from ctrtool, not the RSF)

- **Service access (exactly these four, in this order):**
  `srv:`, `gsp::Gpu`, `fs:USER`, `soc:U`
- **FS access: `0x0000000000008080`** — ctrtool decodes as
  **Direct SDMC** + **Direct SDMC (Write Only)**. SDMC read/write
  **only**: no CTR NAND RO/RW bits, no TW
...[truncated 5016 chars]