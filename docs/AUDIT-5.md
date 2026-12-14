# CODE AUDIT — 3DS Capture, ROUND 6 (Shift 4): THE OPTION B PAIR (§0 SAFETY AUDIT)

**Headline: NO FINDINGS against the artifacts. The capture module (final
S4-MOD2 build) and the launcher contain no NAND path, no non-SDMC
archive, no stock title ID, and no install/patch/replace capability —
in the binaries or in the launcher source. The pair conforms to
DESIGN.md §0.1, §0.2 and the amended §0.4 file list at §11.4, clause by
clause (§7). Nothing in this audit blocks Test Package #6 on §0
grounds.**

Format, classification key, and method follow AUDIT-1.md (rounds 1–2)
and AUDIT-4.md (round 5): binary facts are taken from this auditor's
own `ctrtool` / `verify_cxi.py` runs and raw string/byte sweeps of the
shipped artifacts — never from the build lanes' claims, which were
treated as claims to verify (§1 and §3 disposition each). The launcher
was additionally audited in full source. No audited file was modified.
Evidence files in this lane folder: `ctrtool-final-b3255011.txt`
(final CXI dump), `ctrtool-baseline-b19290ef.txt` (superseded build's
dump, the comparison baseline), `string-sweep.txt` (final pair),
`string-sweep-superseded-b19290ef.txt` (superseded CXI + launcher).

## 0. Subjects and identity (verified, not taken from the lane records)

| Artifact | Size | SHA-256 (this auditor) |
|---|---|---|
| `module-stream/3dscapture.cxi` — FINAL (S4-MOD2 build) | 388,096 B | `b32550117699e384c92669466c02a934c7416e093d257eb499f486c270c79da5` |
| `launcher/3dscapture-launcher.3dsx` | 185,256 B | `f238731a96f0eefb164cafa03b4badf84f09599a4f85331e8f33e57f31b30d05` |
| `launcher/source/main.c` (291 lines) | — | `6e36ecf1912e94ba383b9fcc690e30ea3682f00ddb014ce88c4132ae32c06cb1` |

Both hashes match the brief / LAUNCHER.md §7 exactly. The brief's
original CXI (`b19290ef…`, S4-MOD build) was **superseded mid-audit**
by the S4-MOD2 clean-shutdown rebuild; per the updated brief it is
**not** the packaged artifact. It was fully checked first (hash,
`verify_cxi.py` PASS, ctrtool dump, string sweep — all clean, same
dispositions as §1–§2) and is used below only as the exheader
comparison baseline. STREAM-IMPL.md's S4-MOD2 addendum names
`b3255011…` / 388,096 B as the final build — this auditor's hashes
agree.

## 1. Module exheader — from the binary (check 1)

This auditor re-ran the vendored `module-stream/tools/ctrtool` on the
final CXI (dump saved in this lane) and `verify_cxi.py`:

- `verify_cxi.py`: **PASS** — NCCH magic, content size 758×0x200 ==
  file size 388,096, exheader SHA-256 matches the NCCH header, text
  loads at 0x00100000 (text 84 pages / 0x53A28, ro 0x765C, data
  0x1DE0, bss 0x13A1A0, stack 0x8000).
- Program ID **`00040130000caa02`** (NCCH title id, program id, and
  jump id all agree); product code `CTR-CAPT-STREAM`; **core version
  2**; DescVersion 2; Memory Type BASE; handle table 0x40;
  RunnableOnSleep YES; Access Core 2 NO; affinity mask 1.
- **Service access exactly: `srv:`, `fs:USER`, `soc:U`** — nothing
  else. **No APT, no hid grant** — the DESIGN §9.5 standing control
  point (the `__appInit` rule) is intact on this build.
- **FS access `0x0000000000008080`** — Direct SDMC + Direct SDMC
  (Write Only) only. Accessible Savedata Ids: None; savedata size 0;
  system savedata ids 0; Arm9Capability: **UseDirectSdmc only**;
  allowed interrupts: none.
- **Syscall allowlist (34 entries):** `01, 02, 03, 08, 09, 0A, 13,
  14, 15, 16, 17, 18, 19, 1A, 1B, 1C, 1D, 1E, 1F, 20, 21, 22, 23, 24,
  25, 27, 28, 2A, 2D, 32, 35, 37, 3C, 3D` — thread/event/mutex/
  semaphore/timer/memory-block/sync-request class only (incl.
  CreateMemoryBlock/MapMemoryBlock/UnmapMemoryBlock for soc/thread
  shared memory). No filesystem, title, or FIRM syscall exists in it
  (filesystem reach goes through the `fs:USER` session, confined by
  the FS-access bits above). The list matches `stream.rsf`'s
  SystemCallAccess exactly, and the RSF (UniqueId `0xCAA`, Version 2,
  CoreVersion 2, ServiceAccessControl = the same three services,
  FileSystemAccess = DirectSdmc + DirectSdmcWrite, SaveDataSize 0KB)
  matches the built exheader in every field.

**Baseline diff (the updated brief's condition):** this auditor diffed
the final ctrtool dump against the superseded `b19290ef…` build's
dump. The **only** differing lines are: NCCH signature, exheader hash,
ExeFS hash, .code section hash, and code text size `0x539A8` →
`0x53A28` (+0x80). Every exheader field — services, FS access,
syscalls, core version, program/product IDs, savedata, Arm9Capability,
memory type, stack, ro/data/bss sizes — is **identical**. This
reproduces S4-MOD2's addendum claim exactly, from this auditor's own
dumps. **PASS.**

## 2. Module string sweep (check 2)

Raw ASCII + UTF-16LE string extraction over the final CXI (326
strings; full output in `string-sweep.txt`), every hit dispositioned:

- **Zero hits** for: `nand`, `ctrnand`, `twlnand`, `firm0`, `firm1`,
  `firm`, `boot9`, `title`, `nintendo 3ds`, `extdata`, `savedata`,
  `dbs/`, `am:`, `ns:`, `.cia`. There is no NAND, FIRM, title-install,
  or AM/NS string of any kind in the binary.
- **Path-like strings (complete list):** `sdmc:/3ds-capture/config.txt`,
  `sdmc:/3ds-capture`, `sdmc:/3ds-capture/capture.log` — the module's
  three known SD paths, nothing else on any storage medium. The
  remaining hits are newlib build-host source paths
  (`/home/davem/projects/devkitpro/…/gdtoa-gethex.c` etc. — compiler
  toolchain strings, not console paths) and one 11-byte binary-data
  fragment (`/TF<)VGy#WH`), not a path.
- **Title IDs:** zero TID-shaped ASCII strings. A raw little-endian
  u64 scan for high dword `0x00040130` finds exactly five values, all
  **`00040130000caa02`** (NCCH/exheader identity fields). **No stock
  TID — `0004013000004002` or any other — exists in this binary in
  ASCII or binary form.** The only `00040130` identity present is our
  own.
- **Service-name strings:** the granted `srv:` / `fs:USER` / `soc:U`
  (exheader + log-format literals) plus the libctru `__appInit` table
  class — NOTE N1, §4.

**PASS.**

## 3. The S4-MOD2 delta — source spot-check

The rebuild's only change (addendum claim) is the PM
termination-notification shutdown thread. Spot-checked in
`module-stream/source/main.c` (sha256 `e1803585…`): `shutdown_watch_thread`
(L357) blocks on `srvReceiveNotification` (L361) — a call on the
already-granted `srv:` session — sets `g.shutdown_req` only on
notification `0x100` (L367), and is spawned via the tree's existing
`threadCreate` pattern (L441, 8,192 B stack). A full-tree sweep for
file/service surface (`fopen` / `mkdir` / `FSUSER` / `ARCHIVE_` /
NAND-FIRM-title strings) returns exactly the Round-2 set:
`fopen("sdmc:/3ds-capture/config.txt", "r")` (L173),
`mkdir("sdmc:/3ds-capture")` (L395),
`fopen("sdmc:/3ds-capture/capture.log", "w")` (L396). **No new
service, no new syscall, no new path** — consistent with the §1
exheader identity. The module's runtime file behaviour remains the
Round-2-audited behaviour (AUDIT-1, Tree 7, CLEAN) plus this thread.

## 4. §9.5 control point — the libctru `__appInit` table (NOTE N1)

The final CXI carries the same service-name strings as every prior
build in this project: `APT:S` / `APT:A` / `APT:U`, `hid:USER`,
`hid:SPVR`, `ptm:sysm` (one occurrence each) — libctru's weak
`__appInit` name table, dispositioned in AUDIT-1 Round 2 §3 and
AUDIT-4 N1. Proof posture is unchanged and re-verified where it
matters: **the exheader grants none of them** (§1 — services are
exactly the three named), so the CRT's pre-`main()` APT/hid attempts
are denied by the kernel ACL and cannot become sessions, let alone
NAND paths; the one pre-`main()` session that does open (`fs:USER` +
SDMC mount) is granted and SD-only. The standing control point holds:
**no future exheader for this project may grant APT or hid.** The
launcher .3dsx carries the same table (§6) — under the Homebrew
Launcher those are ordinary userland services, and the launcher's own
code calls none of them beyond the standard loop services.

## 5. Launcher binary sweep (check 3)

Same sweep over `3dscapture-launcher.3dsx` (268 strings):

- **Zero hits** for every denied term in §2's list (`nand`, `firm`,
  `boot9`, `extdata`, `savedata`, `dbs/`, `am:`, `ns:`, `.cia`, …).
  The two `title` hits are the log literals `START PMAPP_LaunchTitle`
  / `STOP PMAPP_TerminateTitle` — the launcher's own action names,
  not title paths or IDs.
- **TID-shaped ASCII strings: exactly two, both our own** —
  `Resident module: 00040130000CAA02` and
  `File: /luma/sysmodules/00040130000CAA02.cxi` (UI text). The raw
  LE-u64 scan finds exactly one `0x00040130` value: `…caa02` (the
  compiled `CAPTURE_PROGRAM_ID`). **No stock TID exists in this
  binary in any form.**
- **Path-like strings (complete list):** `sdmc:/3ds-capture/capture.log`
  (read-only status evidence), `sdmc:/3ds`,
  `sdmc:/3ds/3dscapture-launcher`,
  `sdmc:/3ds/3dscapture-launcher/launcher.log` — all SD, all inside
  the launcher's own folder or the module's log path. Remaining hits
  are newlib build-host paths and UTF-16LE false-positive fragments
  of binary data (`U16://///…`), not paths.
- The .3dsx begins with the `3DSX` header and carries **no exheader**
  — its grants are the Homebrew Launcher chain's (NOTE N3).

**PASS.**

## 6. Launcher source audit (check 4)

`launcher/source/main.c` read in full (291 lines) plus mechanical
sweeps (complete function-call inventory, every string literal, every
hex constant — the file contains exactly **one** hex constant,
`0x00040130000CAA02`).

**(1) Services / sessions used — complete inventory**

| Call site | Service | Class |
|---|---|---|
| `pmAppInit()` L192, `pmAppExit()` L288 | `pm:app` session | USERLAND-SAFE |
| `PMAPP_LaunchTitle(&info, 0)` L230 — `info.programId = CAPTURE_PROGRAM_ID` (L224), `info.mediaType = MEDIATYPE_NAND` (L225), flags 0 | `pm:app` — launches **only our TID** | USERLAND-SAFE (see media-type disposition below) |
| `PMAPP_TerminateTitle(CAPTURE_PROGRAM_ID, 2,000,000,000 ns)` L254–255 | `pm:app` — terminates **only our TID** | USERLAND-SAFE |
| `gfxInitDefault()` / `consoleInit(GFX_TOP)` L183–184, `gfxFlushBuffers`/`gfxSwapBuffers`/`gspWaitForVBlank` loop, `gfxExit()` L289 | gfx/gsp (own framebuffers, top-screen console) | USERLAND-SAFE |
| `hidScanInput()` / `hidKeysDown()` loop | hid (A / X / Y / START) | USERLAND-SAFE |
| `aptMainLoop()` loop condition | apt (standard .3dsx applet loop) | USERLAND-SAFE |
| `svcSleepThread` L241, L263 (1 s / 0.3 s post-action probe delays) | raw svc (sleep only) | USERLAND-SAFE |
| stdio `stat` L95, `fopen(…, "rb")` + `fseek`/`fread` L102–111 on `CAPTURE_LOG_PATH` | fs — SDMC via stdio, **read-only** | SD-ONLY (read) |

No other service is named or called anywhere in the file: no AM, no
NS, no `FSUSER_*` / `ARCHIVE_*` identifier, no socket, no second TID.
`MEDIATYPE_NAND` disposition: it is the media-type **value** PM itself
uses for sysmodule launches (DESIGN §11.3); the loader's CXI branch
does not consult media type, and the constant names no path the
launcher touches — the launcher opens nothing on NAND (its string
sweep contains no NAND string at all, §5; the enum compiles to a
bare integer in the IPC payload). It is a launch parameter for our
own TID, not a NAND access.

**(2) File paths opened or referenced — complete list**

- `sdmc:/3ds/3dscapture-launcher/launcher.log` — own log, `fopen(…, "a")`
  L189; the **only file this app ever writes**.
- `sdmc:/3ds/3dscapture-launcher` — own folder, `mkdir` L188.
- `sdmc:/3ds` — parent folder, `mkdir` L187 (NOTE N2).
- `sdmc:/3ds-capture/capture.log` — the module's log, **read-only**
  (`stat` + `fopen "rb"`, tail scan for status markers). Never opened
  for writing, never truncated, never deleted by this app.
- Display-only text: `/luma/sysmodules/00040130000CAA02.cxi` appears
  once as a printed UI string (L-draw, "File: …") — it is never
  opened, read, written, or passed to any call.

**(3) Write operations and destinations — complete list**

| Write | Destination | Class |
|---|---|---|
| `fprintf`/`fflush` via `llog`/`llog_note` (L63–74), `fclose` L287 — all through the single `ownLog` handle | `sdmc:/3ds/3dscapture-launcher/launcher.log` | SD-ONLY |
| `mkdir` L188 | `sdmc:/3ds/3dscapture-launcher/` (own folder) | SD-ONLY |
| `mkdir` L187 | `sdmc:/3ds/` (standard homebrew parent, if absent) | SD-ONLY (NOTE N2) |
| `printf` throughout `draw()` | own top-screen console (framebuffer) | USERLAND-SAFE |
| `memset`/`snprintf`/`strtok_r` traffic | own RAM / stack buffers | USERLAND-SAFE |

There is **no** `remove`/`unlink`/`rename`/`rmdir`, no write-mode
open of any path outside its own folder, and no code path that
installs, patches, copies, or modifies any file — the only mutating
operations in the program are the two `pm:app` calls against our own
TID (user-triggered, A / X) and the appends to its own log. The
header comment's one `"w"` string (L28) describes the *module's*
open mode for `capture.log`, in prose; the launcher's own fopen
modes are `"a"` and `"rb"` only (sweep-verified).

**(4) Behavioural honesty (spot-verified against the source):** the
status display is inference from the last pm:app Result + the
module log's presence/markers, and is labelled "inference" on screen
(`draw()`, `probe_summary()`); a second A press is worded as "already
running or started — PM success covers both", never as a fresh-start
claim. Exit (START) closes the log, calls `pmAppExit()` if init
succeeded, `gfxExit()`, and returns — nothing of the launcher stays
resident. **PASS.**

## 7. Clause-by-clause ruling — §0.1 / §0.2 / §11.4

**§0.1 (SD-card only).**
- *Entirely files on the SD card:* module = one `.cxi` file in
  `/luma/sysmodules/` under its own TID filename; launcher = one
  `.3dsx` in `/3ds/3dscapture-launcher/`; config on SD. ✔
- *Zero NAND writes:* no NAND path, archive, or service exists in
  either binary or in the launcher source (§§2, 5, 6); the module's
  exheader FS access is Direct-SDMC-only (§1), so even a hypothetical
  rogue path in module code could not reach NAND through `fs:USER`. ✔
- *Zero FIRM changes:* no FIRM string or capability in either
  artifact; neither exheader/RSF carries any ARM9 capability beyond
  UseDirectSdmc. ✔
- *Zero system-title installs or modifications:* no CIA in the pair,
  no AM service named or called anywhere; nothing is installed. ✔
- *Runtime RAM only:* the module is served from the SD file by the
  loader for its own TID at launcher request; the launcher is an
  ordinary .3dsx run. Power-off leaves nothing on the console. ✔

**§0.2 (rejected by name).**
1. *Custom/modified system titles to NAND* — none; nothing installs. ✔
2. *Patched/custom FIRM* — none. ✔
3. *Replacing or patching stock sysmodules* — **the Option B shape
   itself is the compliance evidence:** the module carries only its
   own identity `00040130000caa02`; the sweeps prove no stock TID
   string exists in either binary (§§2, 5); the SD filename is our
   TID's own; no stock file is shadowed, substituted, or patched.
   Option A was declined by Nate and is not used (§11.1). ✔
4. *Ctrnand-resident Luma fork* — the package touches no Luma file;
   it uses the sysmodules folder exactly as the installed Luma
   provides it. ✔
5. *B9S-level anything* — none. ✔

**§11.4 (amended §0.4 file list).** The pair *is* rows 1–2 of the
amended list, byte-for-byte the audited artifacts: row 1
`/luma/sysmodules/00040130000CAA02.cxi` (inert until launched — the
binary contains no autostart mechanism and §11.3's vehicle is the
launcher), row 2 `/3ds/3dscapture-launcher/3dscapture-launcher.3dsx`
plus its runtime `launcher.log` in the same folder (declared in the
row's own text). Rows 3–4 (`/3ds-capture/config.txt`,
runtime `capture.log`) are the module's, unchanged. Removal per
§11.4/§0.5 — delete rows 1–2 and `/3ds-capture/`, reboot — leaves no
launchable TID and a stock console. ✔

**§11.2/§11.3 (the Option B promises).** Nothing in either artifact
starts at power-on; the module runs only after the launcher's
LaunchTitle, and the persistence mechanism (§11.3) is a property of
PM's lifetime rules, not of any hook in these files. The launcher
offers Stop (`TerminateTitle`) as §11.3 specifies, and the module
now shuts down cleanly on it (§3). ✔

**§0.6 (test hardware).** Not an artifact property; discharged by
Test Card #6 (dev unit only, red XL excluded by name). ✔

## 8. Notes (non-blocking)

- **N1** — libctru `__appInit` APT/hid/ptm name strings present in
  both binaries; ungranted in the module's exheader, attempts denied
  and inert; §9.5 standing control point (§4 above). In the launcher
  they are the ordinary .3dsx CRT table under hbldr grants.
- **N2** — the launcher creates `sdmc:/3ds` (the standard homebrew
  parent folder) with `mkdir` if absent, in addition to its own
  folder. SD-only, idempotent, inside the allowed `3ds/` root, and
  the folder is the Homebrew Launcher's own root — recorded so the
  "only writes its own log" shorthand is precise: its only *file*
  write is its own log; its only directory creations are its own
  folder and that parent.
- **N3** — the .3dsx carries no exheader; its service grants are
  inherited from the Homebrew Launcher descriptor chain and cannot
  be limited by the artifact itself (AUDIT-4 N3 posture). Its audited
  behaviour (§6) uses only pm:app + loop services + SD stdio.
  Whether `pmAppInit` succeeds from hbldr on the test console rests
  on Luma's SM service-ACL removal (LAUNCHER.md §5) — a runtime
  property this package's hardware run tests first; a failure is
  reported by the launcher with its Result code, not silently.
- **N4 (package-gate note, not an artifact finding)** — the v1
  package verifier's bare-title-ID regex (`0004` + 12 hex) predates
  §11.4 and flags the mandated filename
  `luma/sysmodules/00040130000CAA02.cxi` itself. Recorded in full in
  the Package #6 staging record; the filename is §11.4's, the
  verifier was not edited, and the flag is a false positive against
  our own sysmodule TID — it does not reflect any property of these
  artifacts.

## Signed verdict block

```
Auditor:        Lane s4-audit-pkg — §0 safety audit, Round 6 (Option B pair)
Date:           2026-12-11
Scope:          module-stream/3dscapture.cxi FINAL S4-MOD2 build
                (388,096 B, sha256 b3255011…), launcher/
                3dscapture-launcher.3dsx (185,256 B, sha256
                f238731a…) and launcher/source/main.c (291 lines);
                superseded CXI b19290ef… checked as the exheader
                baseline only and NOT packaged.
Method:         Own ctrtool dump + verify_cxi.py PASS on the final
                CXI; full ctrtool-dump diff vs the superseded build
                (only signature/exheader-hash/ExeFS-hash/.code-hash
                lines and text size 0x539A8→0x53A28 differ); ASCII +
                UTF-16LE string sweeps and raw LE-u64 TID scans of
                both binaries with every hit dispositioned; full
                launcher source read + complete call/string/constant
                inventories; module source spot-check of the S4-MOD2
                delta (shutdown thread on granted srv:, no new
                path/service/syscall).
Checks:         (1) Module exheader: services exactly srv:/fs:USER/
                    soc:U, FS access 0x8080 Direct-SDMC-only, core
                    version 2, program ID 00040130000caa02, 34-entry
                    syscall list of the thread/memory/sync class,
                    NO APT/hid grant (§9.5) — PASS (§1).
                (2) Baseline identity: final exheader == superseded
                    build's in every field except code/hash values
                    — PASS (§1).
                (3) String sweeps: zero NAND/ctrnand/FIRM/title/
                    extdata/savedata hits in either binary; the
                    only 00040130 identity anywhere (ASCII or
                    binary) is our own caa02; no stock TID string
                    exists — PASS (§§2, 5).
                (4) Launcher source: only writes are its own SD
                    log (+ own-folder/parent mkdirs, SD-only); only
                    service calls are pm:app Launch/Terminate of
                    our TID + stdio/gfx/hid/apt loop services; no
                    install/patch/write path outside
                    /3ds/3dscapture-launcher/ — PASS (§6).
                (5) Clause ruling vs §0.1 / §0.2 / §11.4 — conforms
                    on every clause (§7).
Verdicts:       3dscapture.cxi (b3255011…)   CLEAN-WITH-NOTES (N1)
                3dscapture-launcher.3dsx    CLEAN-WITH-NOTES (N1, N2, N3)
Flagged items:  none in either artifact. No NAND path, no non-SDMC
                archive, no stock identity, no install/patch/replace
                capability — in the binaries or the launcher source.
Notes:          N1–N3 are standing/disclosed properties (libctru CRT
                table; the sdmc:/3ds parent mkdir; the .3dsx's
                launcher-inherited grants), not defects. N4 records
                a verifier false positive against the §11.4 filename,
                not an artifact property. Nothing blocks Test
                Package #6 on §0 grounds.
```
