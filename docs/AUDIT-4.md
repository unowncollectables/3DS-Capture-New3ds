# CODE AUDIT — 3DS Capture, ROUND 5 (Shift 3): PROBE2 PATH-BATTERY (§0 SAFETY AUDIT)

**Headline: NO FINDINGS. No write path to any window VA, no NAND path,
no non-SDMC archive, no ungranted service — in the source or in any of
the three built binaries. Nothing in this audit blocks the probe2
battery on §0 grounds.**

Format, classification key, and method follow AUDIT-1.md (rounds 1–2)
and AUDIT-2/3 (rounds 3–4): the full source read line by line;
mechanical sweeps for every FS call, every write destination, every
window dereference, and NAND/archive/AM/FIRM identifiers; binary facts
taken from this auditor's own ctrtool runs, `nm`/`objdump` symbol and
disassembly inspection, link-map inspection, and raw string/opcode
scans of the shipped artifacts — never from PROBE2-IMPL.md's claims,
which were treated as claims to verify (§7 dispositions each). No
audited file was modified.

## 0. Subject and identity (verified, not taken from the lane record)

| Artifact | Size | SHA-256 (this auditor) |
|---|---|---|
| `probe2.3dsx` | 111,288 B | `af409f8883d2d9a06c20e0e25ac76287ab34f43dd7dce63ba0f48a3a785d5642` |
| `probe2-baseline.cxi` | 117,760 B | `67036726094ba9bdb1cdac3c5e3ab74106fb1209100f5289199a6f17c93ccda4` |
| `probe2-mapping.cxi` | 117,760 B | `be26d59c025a638ee16c820b1666c245b64e4530800627b5371027b59dbfa05f` |

Source: `module-probe2/source/main.c` (1,301 lines,
`d4c5ad57…0102b7`), `module-probe2/source/backdoor.s` (15 lines,
`7b864703…51b16`). All six hashes match PROBE2-IMPL.md §1 exactly, and
the copies inside `module-probe2/` are byte-identical to the lane
folder's artifacts (hashes re-run on both). `probe2.rsf` hashes
`03e898a4…` — byte-identical to the original audited probe's RSF, as
claimed. `verify_cxi.py` run by this auditor on both CXIs: **PASS**
(NCCH magic, content size == file size, exheader SHA-256, text at
0x00100000, text 0x16E88 / ro 0x2190 / data 0x1D70 / bss 0x60A0, stack
0x8000).

## 1. File access — SDMC only (check 1)

Every FS call in `main.c`, enumerated and dispositioned:

| Line(s) | Call | Disposition |
|---|---|---|
| 718–719 | `FSUSER_OpenArchive(&g_sdmc, ARCHIVE_SDMC, PATH_EMPTY)` | The **only** archive open in the file. No other `ARCHIVE_*` constant or numeric archive ID exists anywhere in the source (grep-verified). |
| 722–723 | `FSUSER_CreateDirectory(g_sdmc, "/3ds-capture")` | SD-only (on the SDMC archive). |
| 725–736 | `FSUSER_OpenFile("/3ds-capture/config.txt", FS_OPEN_READ)` + `FSFILE_Read` + `FSFILE_Close` | Config read is SD-only and read-only. |
| 742–745 | `FSUSER_OpenFile(LOG_PATH, FS_OPEN_WRITE \| FS_OPEN_CREATE)` + `FSFILE_SetSize(…, 0)` | The vehicle's log only: `/3ds-capture/capture.log` (CXI) or `/3ds-capture/app-probe.log` (app), via the `LOG_PATH` defines at main.c:44/47. |
| 115, 147 | `FSFILE_Write` (per-line + ring flush) | Only ever on the one log handle. |
| 1283–1285 | `FSFILE_Close`, `FSUSER_CloseArchive`, `fsExit` | Teardown only. |

No `fopen`/`open`/`mkdir` exists in the source at all — filesystem
reach is the explicit FSUSER calls above, all on the SDMC archive,
and the exheader's FS access `0x8080` (Direct SDMC + Direct SDMC
Write Only, §4 below) confines them to the SD card in any case.
**No NAND path exists in this file. CLEAN.**

## 2. The bit-31 window is read-only in code (check 2)

The window is writable hardware-wise; the read-only posture is code
discipline, so every dereference was enumerated:

- **`win_reg()` (main.c:461–464)** — the only register accessor:
  `return *(const volatile u32 *)BIT31(pa);` — a load, nothing else.
  All 16 call sites (main.c:796–805, 831–836) assign the *returned
  value* to locals.
- **`window_pixel_read()` (main.c:482–517)** — source is
  `const volatile u8 *src` (L486); reads are `first64[i] = src[i]`
  (L490) into an own stack buffer, and `checksum_window(src, …)`
  (L503, L510).
- **`checksum_window()` (main.c:235–255)** — takes
  `const volatile u8 *src`; its only writes are to its own stack
  staging array (`stage[i] = src[off+i]`, a read of the window).
- **DSP step (inherited from the Package #4 variant, audited as
  AUDIT-3 H3)** — `memcpy(&fc, area + 0x7FFE, …)` (L547) and
  `memcpy(out, area + 0xA80, 640)` (L549): the DSP area is the
  **source** of both copies; destinations are own stack locals.
  `svcInvalidateProcessDataCache` on the area (L543) is the read-side
  cache operation dispositioned in AUDIT-3 §2 (SVC 0x55, in the
  exheader allowlist); there is no `svcFlushProcessDataCache` on any
  window address anywhere (the only flush, L1059, targets the probe's
  own `frame_buf`).
- **Complete write-destination sweep** (every `memset`/`memcpy`/
  `memmove`, every pointer/array assignment in the file): destinations
  are the log ring (L134, L137), `g_paths` (L172, L678), the IPC
  command buffer (own thread TLS), `GSPGPU_CaptureInfo` copy **from**
  cmdbuf (L372), the GX relay queue in the probe's **own**
  `svcMapMemoryBlock`-mapped shared memory (L422), own `MemInfo`/
  `PageInfo` structs (L444–445, L571–572, L935), own DSP observation
  structs (L552–555), the config-parse buffer (L191, L197 — own RAM),
  `frame_buf` (L1058 — own `linearAlloc` buffer), and `bd_dst`
  (L1208 — own static buffer, §3). **No window VA — bit-31, static, or
  DSP — appears as a destination in any of them.**
- **GX attempt (V6)** — `gxcmd[1] = src_va` (main.c:1065) is the
  transfer **source**; `gxcmd[2] = (u32)frame_buf` (L1066) is the
  destination, and `frame_buf` is the probe's own `linearAlloc`'d
  buffer (L683). Even in the `src_kind=bit31-window` case the window
  VA is only ever a GPU read source. No `osConvertVirtToPhys`
  anywhere.
- **V9 backdoor body** — destination is `a->dst` = `bd_dst`, the
  module's own static buffer (§3).

**No write path to any window VA exists in this source. CLEAN.**

## 3. V9 `svcCustomBackdoor` body (check 3)

- **Source (main.c:647–672, inside `#ifdef VEHICLE_APP`):**
  `bd_copy_kernel()` is a volatile byte-copy loop —
  `d[i] = s[i]` (L669) — with `s` a `const volatile u8 *` from
  `a->src_kva` and `d` from `a->dst`; it then sets `a->done = 1`
  (L670). No function calls of any kind in the body.
- **Binary confirmation (app ELF, this auditor's disassembly):**
  `bd_copy_kernel` at 0x00100958 disassembles to exactly that loop —
  `ldrb r2, [ip, r3]` / `strb r2, [r1, r3]` with **zero `bl`
  instructions** — writing only the destination bytes and the `done`
  word at `[r0, #12]`. The compiler did not turn it into a `memcpy`
  call. The stub at 0x001034b8 is `svc 0x80; bx lr`, matching
  `backdoor.s`.
- **Containment:** destination is `bd_dst`, a 64-byte static buffer
  in the module's own BSS (main.c:1207); size is the fixed literal 64
  (L1213); the source PA is `g_top_phys`, which is only reachable
  after V2's sanity gate (`g_addr_ok`, L1196 — nonzero / 8-aligned /
  VRAM-or-FCRAM range / stable-over-100 ms / coherent, L818–845), and
  the kernel-VA offset is selected by kernel minor version exactly as
  specified (L1204–1206). Writes outside the module's own buffer:
  none — the only stores are to `bd_dst[0..63]` and `args.done`, both
  module-owned.
- **App-vehicle only, verified in the binaries, not just the source:**
  `arm-none-eabi-nm` shows `svcCustomBackdoor` and `bd_copy_kernel`
  **absent** from both `probe2-baseline.elf` and
  `probe2-mapping.elf` (present in the app ELF). Both CXI link maps
  list `.text.svcCustomBackdoor` under **Discarded input sections**
  (baseline map line 318; discarded block begins line 295) — the
  section was garbage-collected, not merely uncalled. Raw opcode
  scan: the ARM `svc 0x80` encoding (`80 00 00 EF`) occurs **0 times**
  in each CXI and exactly **1 time** in `probe2.3dsx` (the stub).
  The CXI code path logs the step SKIPPED
  (`cxi-vehicle-not-attempted`, main.c:1236–1238, `#else` branch).
  Additionally, SVC 0x80 does not appear in either CXI's exheader
  syscall allowlist (§4), so the CXI could not invoke it even if code
  remained. **CLEAN.**

## 4. Exheaders from the binaries (check 4)

This auditor re-ran the vendored `ctrtool` on both shipped CXIs; the
fresh dumps are **byte-identical** to the lane's saved
`probe2-baseline-ctrtool.txt` / `probe2-mapping-ctrtool.txt`.

Both CXIs (from the dumps):

- Program ID `00040130000caa01`, product `CTR-CAPT-PROBE`, Memory
  Type BASE, stack 0x8000, handle table 0x40, runnable on sleep,
  Access Core 2 NO.
- **Service access exactly: `srv:`, `gsp::Gpu`, `fs:USER`, `soc:U`**
  (in that order). **No APT, no hid** — the §9.5 standing control
  point is intact.
- **FS access `0x0000000000008080`** — Direct SDMC + Direct SDMC
  (Write Only) only; Accessible Savedata Ids: None; savedata size 0;
  system savedata ids 0; Arm9Capability: UseDirectSdmc only; allowed
  interrupts: none.
- **Syscall allowlist (38 entries):** `01, 02, 03, 08, 09, 0A, 13,
  14, 15, 16, 17, 18, 19, 1A, 1B, 1C, 1D, 1E, 1F, 20, 21, 22, 23, 24,
  25, 27, 28, 29, 2A, 2D, 32, 35, 37, 3C, 3D, 54, 55` — thread/event/
  memory/query/cache/sync-request class only; no filesystem, title,
  or FIRM operation, and no 0x80 (CustomBackdoor). Identical to the
  original probe's allowlist.
- **Baseline vs mapping diff** (this auditor's own dump diff; agrees
  with the lane's `exheader-diff-baseline-vs-mapping.txt`, 42 lines):
  signature and hash lines only, plus exactly one capability line in
  the mapping CXI —
  **`StaticMapping: 0x1F000000-0x1F5FFFFF:r`** — the read-only bit is
  set, and nothing else differs. The RSF diff is the same single
  addition (`probe2-map.rsf:41–43`, the `MemoryMapping:` block);
  every other RSF line is identical.

**The .3dsx carries no exheader.** Verified: the file begins with the
`3DSX` magic (header size 32) and contains no NCCH structure. Its
service and filesystem grants are whatever the Homebrew Launcher's
descriptor chain gives the launched app at runtime — they are not a
property of this artifact and cannot be audited from it. What *is*
audited for the app vehicle is its behaviour in source (§§1–3, 5):
the same SDMC-only file access, the same read-only window discipline,
plus V9, which is app-only by design (§3). This is the same posture
as the Round-1-audited .3dsx spikes. **CLEAN (both CXIs);
CLEAN-WITH-NOTES for the .3dsx (note N3 below).**

## 5. No `gspInit`, no blocking acquire (check 5)

- **Source:** `gspInit` occurs only in comments explaining its
  absence (main.c:6, 313, 699, 380). All GSP work is raw IPC on the
  probe's own `srvGetServiceHandle` session (`raw_gsp_open`,
  L317–324): ImportDisplayCaptureInfo cmd `0x00180000` (L364),
  ReadHWRegs cmd `0x00040080` (L348), RegisterInterruptRelayQueue
  cmd `0x00130042` (L377), TriggerCmdReqQueue `0x000C0000` (L402),
  Unregister `0x00140000` (L391).
- **The only right call is TryAcquireRight** — raw IPC cmd
  `0x00150002` (`raw_try_acquire_right`, L327–339), flags word 0,
  non-blocking by construction; on failure V6 logs and SKIPs
  (L1019–1022), never retries or blocks.
- **ReleaseRight is unconditional after a successful acquire:**
  `raw_release_right()` (cmd `0x00170000`, L341–346) is called in
  straight-line code at the end of the acquired branch
  (main.c:1129–1132); there is **no `return` anywhere between the
  acquire and the release** in the V6 block (verified by scan of
  L995–1140), and it runs on both the transfer-success and
  transfer-failure/timeout paths.
- **Binary:** `.text.gspInit` appears in all three link maps only
  under Discarded input sections (e.g. baseline map line 1102,
  address 0) and the `gspInit` symbol is absent from all three ELFs —
  PROBE2-IMPL.md §6's GC claim is accurate. The libctru symbol
  `GSPGPU_AcquireRight` *is* linked into all three ELFs, but its
  **only caller** in both the baseline CXI ELF and the app ELF is
  `aptWaitForWakeUp.isra.0` (this auditor's disassembly cross-ref) —
  libctru APT internals, reachable only on `aptInit`'s success path.
  No project code calls any `GSPGPU_*` wrapper, `aptInit`,
  `aptMainLoop`, or any APT entry point. In the CXIs the APT path is
  additionally dead because APT is ungranted (§4, §6-N1). **CLEAN.**

## 6. String scan of all three binaries (check 6)

Raw case-insensitive byte scan + `strings`, every hit dispositioned:

- **Zero hits in all three artifacts** for: `nand`, `ctrnand`,
  `twlnand`, `firm0`, `firm1`, `boot9`, `am:`, `ns:`, `dsp::DSP`,
  `csnd`, `ndsp`, `Nintendo 3DS`, `extdata`, `savedata`, `title/`.
  (The DSP step's hits for the substring `dsp` are only its own
  `3DSCAP DSP …` log formats and area constants — no DSP service
  name exists, exactly as in AUDIT-3 §3.)
- **Granted-name hits (expected):** in the CXIs, `srv:` / `gsp::Gpu`
  / `fs:USER` / `soc:U` appear at file offsets 0x450/0x850 (the
  exheader's own service list) and again in .rodata (the probe's
  session-census literals); `/3ds-capture` ×3 per artifact = the
  directory, config, and log SD paths of §1.
- **NOTE N1 — the libctru table class (AUDIT-3 N2 precedent):**
  `APT:S` / `APT:A` / `APT:U` / `hid:USER` / `hid:SPVR` / `ptm:sysm`
  strings are present in all three binaries (CXIs at contiguous
  offsets 0x193F4–0x1942C; .3dsx at 0x187CC–0x18804) — libctru's weak
  `__appInit` service-name table, the identical class dispositioned
  in AUDIT-1 §3 and AUDIT-3 N2. Proof they are ungranted/unreachable
  as a §0 path in the CXIs: (a) neither exheader grants APT, hid, or
  ptm (§4 — services are exactly the four named); any
  `srvGetServiceHandle` for those names is denied by the kernel ACL,
  and `__appInit` ignores the failure (established by disassembly in
  AUDIT-1 Round 2 §3 for this same CRT chain; the `__appInit` →
  `aptInit` call is present at baseline-ELF 0x105A0C, same shape);
  (b) the one extra session the CRT path does open, `fs:USER` + SDMC
  mount, is granted and SD-only. In the .3dsx the same CRT attempts
  are ordinary userland-app startup under launcher grants (Round-1
  spike posture) and open nothing beyond what §1's source behaviour
  uses. The §9.5 control point stands unchanged: **no future exheader
  for this project may grant APT or hid.**

## 7. PROBE2-IMPL.md claims — verification summary

| Claim | Result |
|---|---|
| Artifact/source hashes (§1) | **Verified** — all match (§0 above). |
| Baseline RSF byte-identical to original probe's RSF (§1, §4) | **Verified** — hash `03e898a4…` in both trees. |
| Exheader diff = sig/hash + one StaticMapping line (§4) | **Verified** — own ctrtool dumps, byte-identical to lane dumps; diff as claimed. |
| No `gspInit`; `.text.gspInit` GC'd (§6) | **Verified** — discarded-section listing + symbol absent, all three builds. |
| Window read-only in code (§6) | **Verified** — §2 sweep; no window destination exists. |
| SD-only; no nand/ctrnand/twl strings in CXIs (§6) | **Verified and extended** — §6 scan of all three artifacts, zero hits. |
| Backdoor GC'd in CXIs, symbol absent (§6) | **Verified** — §3 (nm, link map, svc-0x80 opcode count 0). One wording correction, not a discrepancy: `backdoor.s`'s own header comment says the CXI "links it but never calls it" — in fact the section is discarded at link time, so the CXI does not link it at all. The IMPL's account is the accurate one. |
| Release right immediately after transfer (§2, V6 row) | **Verified with a precision:** release is straight-line and unconditional *within the acquired branch*, on success and failure paths alike (§5) — which is stronger than "after the transfer." |
| Deviations D1–D5 (§7) | Safety relevance only: D1/D3 are ordering/gating of read attempts; D2 changes which VA is the GX **source** (destination unchanged, own buffer); D4 removes a re-validation loop (less GSP surface, not more); D5 is evidence criteria. **None has §0 relevance.** |

## 8. Notes (non-blocking)

- **N1** — libctru `__appInit` APT/hid/ptm name strings present in
  all three binaries; ungranted in both CXI exheaders, attempts
  denied and inert; §9.5 standing control point (§6 above).
- **N2** — `GSPGPU_AcquireRight` is linked (via libctru `apt.o`) in
  all three ELFs with its sole caller inside libctru's APT wake-up
  path; no project code path reaches it, and the blocking acquire it
  implements is never invoked by the battery — V6's only right call
  is the raw non-blocking TryAcquireRight (§5).
- **N3** — the .3dsx inherits the Homebrew Launcher's grants, which
  the artifact itself cannot express or limit (§4). Its audited
  source behaviour is identical to the CXI vehicle's plus V9; V9's
  kernel-side copy is by-design, app-only, self-contained, and
  destination-confined to the module's own buffer (§3). Whether
  SVC 0x80 is serviced at runtime depends on the console's Luma
  k11-extension configuration — a runtime property, not a file or
  §0 property; a denial simply returns without the done flag set
  and is logged as `done-flag-clear`.

## Signed verdict block

```
Auditor:        Lane s3-audit3 — §0 safety audit, Round 5 (probe2)
Date:           2026-12-11
Scope:          module-probe2/ source (main.c 1301 lines, backdoor.s,
                probe2.rsf, probe2-map.rsf) and the three artifacts
                probe2.3dsx (af409f88…), probe2-baseline.cxi
                (67036726…), probe2-mapping.cxi (be26d59c…).
Method:         Full source read; per-call FS disposition; complete
                write-destination and window-dereference sweeps;
                own ctrtool dumps of both CXIs (byte-identical to the
                lane's saved dumps) and own exheader/RSF diffs;
                verify_cxi.py PASS on both CXIs; nm/objdump symbol,
                section, link-map (discarded-sections) and
                disassembly checks (bd_copy_kernel body, __appInit
                chain, GSPGPU_AcquireRight caller cross-ref);
                svc-0x80 opcode scan; raw + strings scan of all
                three binaries with every hit dispositioned.
Checks:         (1) SDMC-only file access — PASS (§1).
                (2) Window read-only in code, incl. GX destination
                    and V9 body — PASS, no write path (§2).
                (3) V9 self-contained, own-buffer only, app-only,
                    GC'd/absent in both CXIs — PASS in source AND
                    binaries (§3).
                (4) Exheaders: services exactly srv:/gsp::Gpu/
                    fs:USER/soc:U, FS 0x8080, mapping CXI adds the
                    single read-only StaticMapping line and nothing
                    else, no APT/hid, SVC list sane — PASS (§4).
                    .3dsx carries no exheader (launcher-inherited
                    grants); behaviour audited in source.
                (5) No gspInit, no blocking acquire; TryAcquireRight
                    is the only right call; ReleaseRight
                    unconditional after a successful acquire — PASS
                    (§5).
                (6) String scan: zero NAND/system-path or forbidden-
                    service hits; APT/hid/ptm hits are the known
                    libctru __appInit table class, ungranted in the
                    CXIs — PASS (§6).
Verdicts:       probe2-baseline.cxi   CLEAN-WITH-NOTES (N1, N2)
                probe2-mapping.cxi    CLEAN-WITH-NOTES (N1, N2)
                probe2.3dsx           CLEAN-WITH-NOTES (N1, N2, N3)
Flagged items:  none in any artifact. No NAND path, no non-SDMC
                archive, no write to any window VA, no AM/title/
                FIRM operation, no APT/hid grant — in source or in
                the binaries.
Notes:          N1–N3 are standing/disclosed properties (libctru
                CRT table + linked-but-unreached AcquireRight; the
                .3dsx's launcher-inherited grants), not defects.
                Nothing blocks the probe2 battery as built.
```
