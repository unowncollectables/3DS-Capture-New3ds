# 3DS Capture — Launcher (Lane S4-LAUNCHER)

**What this is:** the Option B launcher for 3DS Capture. A zero-install
Homebrew-Launcher **`.3dsx`** (SD-only files, nothing installed —
DESIGN.md §0). Nate chose Option B on 2026-12-11: after each power-on,
the user opens this launcher once and taps **Start capture**; the
resident capture program is then launched via `pm:app` and stays
resident for the whole session (HOME menu, every title, game
switches). This launcher itself does **not** stay resident.

**Status:** built on this machine (2026-12-11). **Not hardware-tested
yet, and no test package was staged by this lane** (per instructions).

---

## 1. The module it launches

| Item | Value |
|---|---|
| Program ID | `0x00040130000CAA02` |
| On-SD file (loaded by Luma for that ID) | `/luma/sysmodules/00040130000CAA02.cxi` |
| Launch call | `PMAPP_LaunchTitle` with `FS_ProgramInfo{ programId = 0x00040130000CAA02ULL, mediaType = MEDIATYPE_NAND }`, `launchFlags = 0` |
| Stop call | `PMAPP_TerminateTitle(0x00040130000CAA02ULL, timeout = 2,000,000,000 ns)` (2 s, the unit the pm:app IPC takes) |
| Session setup | `pmAppInit()` at launcher start; `pmAppExit()` on clean exit |

Per the task spec, PM returns success from `LaunchTitle` if the module
is **already running** — so a second Start tap is a harmless no-op.
The UI is designed around that: a successful Start is worded
*"capture started (capture was already running or started — PM
success covers both)"*, never as a claim of a fresh start. There is no
way for this app, from that Result alone, to tell the two apart.

The low byte `02` of the program ID matters: Luma's PM `LaunchTitle`
wrapper panics when launching a `00040130…` sysmodule ID whose low
byte ≠ the kernel core version (2) — see
`lanes/s3-launch/LAUNCH.md` §4.4. `…caa02` is the safe form; `…caa01`
(the streaming module's original ID in DESIGN.md §9.2) would panic PM
on this direct-`LaunchTitle` path.

## 2. Controls and display (top screen)

The UI is a plain text console on the **top screen only**
(`consoleInit(GFX_TOP, NULL)`):

- Title line: `3DS Capture`, plus the module ID and its SD filename.
- A **status line** (see §3 — labelled in-app as inference).
- A **last-action line** in plain words, with the **raw Result code in
  hex** under it (`0x%08lX`, plus success/failure):
  - Start success → "capture started (capture was already running or started — PM success covers both)"
  - Start failure → "Start capture FAILED — see Result code"
  - Stop success → "stop sent"
  - Stop failure → "Stop FAILED — see Result code (module may not be running)"
  - `pm:app` init failure is shown at boot and Start/Stop presses are
    then reported as skipped (and logged as such), not attempted.
- Controls:
  - **A** = Start capture
  - **X** = Stop capture
  - **Y** = Refresh status (re-probe, §3)
  - **START** = Exit launcher

Exit is clean and ordinary: the launcher logs its exit, closes its
log, calls `pmAppExit()` (if init succeeded) and `gfxExit()`, and
returns from `main()` — back to the Homebrew Launcher / HOME. Nothing
about the launcher remains resident; only the capture module it
launched (if any) stays up, which is the whole point of Option B.

## 3. Status detection — what was actually implemented

**There is no heartbeat to read, and this launcher does not invent
one.** Verified against `module-stream/source/main.c` on 2026-12-11:

- The streaming module opens `sdmc:/3ds-capture/capture.log` **once, at
  boot**, in `"w"` mode (truncating any previous boot's log), and only
  if logging is enabled in its config (default: on).
- It writes a boot block (`3DSCAP BOOT`, `CONFIG`, `MEM`, `SVC …`,
  `FB …`, `NET …`, `SELFTEST result=…`), then its supervisor loop
  flushes its RAM log ring to the file every 500 ms — **but only lines
  actually produced are written.** New lines appear on events (ladder
  changes, client connect/disconnect, discovery probes answered) and,
  **while a client is connected**, a `STATS` line every 5 s.
- An idle-but-resident module (no viewer connected) may therefore
  write **nothing for a long time**. The module writes **no lock file
  and no periodic heartbeat line**. File mtime is *not* a heartbeat.

So the implemented status is **inference, labelled as inference on
screen**, from exactly two evidence sources:

1. **The Result of the last `LaunchTitle` / `TerminateTitle` call**
   made by this launcher (shown verbatim, hex, §2).
2. **`capture.log` evidence**, probed at launcher boot, ~1 s after a
   Start attempt (to give the module time to boot and write), ~0.3 s
   after a Stop attempt, and on **Y**:
   - presence of `sdmc:/3ds-capture/capture.log` (`stat`),
   - its size and `st_mtime` (displayed as a modified date/time),
   - markers in its last 4 KiB: `3DSCAP BOOT`, `NET state=LISTENING`,
     `SELFTEST result=INERT`, `SELFTEST result=DEGRADED`, and the last
     `3DSCAP …` line (shown truncated).

Plain-words summaries produced from that probe:

- no file → "no capture.log found — no evidence the module has run"
- `INERT` marker → "module log says it went INERT (see its log)"
- `BOOT` + `LISTENING` → "module log says BOOT + LISTENING (inference: resident)"
- `BOOT` only → "module log has a BOOT line (inference only)"
- file but no BOOT marker in tail → "capture.log exists but no BOOT marker in its tail"

**Honest limit, stated for the record:** a present, LISTENING log
proves the module booted and reached listening *at some point since
the log was last truncated*; it does not by itself prove the module is
alive at the moment the launcher looks. Conversely, a missing log
proves nothing if the module's config has logging off. If a true
live-status answer is ever required, the module would need a real
heartbeat (e.g. a periodic line or a lock file refreshed on a timer) —
that is a module-stream change, out of this lane's scope, and it was
**not** faked here.

## 4. The launcher's own log

- Path on SD: **`/3ds/3dscapture-launcher/launcher.log`**
  (opened in append mode; the folder is created if absent).
- One line per event: launcher boot, `PMAPP_INIT`, each
  `START PMAPP_LaunchTitle`, each `STOP PMAPP_TerminateTitle`, skipped
  actions when pm:app is not connected, status refreshes, and clean
  exit — each action line carrying its **Result code in hex** and
  OK/FAILED.
- Every line is `fflush`ed immediately, so a later hang/crash does not
  lose the record of what was attempted.
- Timestamp-less by design: no reliable boot count is available to a
  `.3dsx`, and the spec accepts action + result per line.

## 5. Services used, and the exheader / SM-ACL position

A `.3dsx` has no exheader of its own: it runs under the Homebrew
Launcher's (hbldr's) exheader and service grants. The code in
`source/main.c` uses exactly:

| Facility | Use in this launcher |
|---|---|
| `pm:app` (`pmAppInit`, `PMAPP_LaunchTitle`, `PMAPP_TerminateTitle`, `pmAppExit`) | Start/stop the capture module — the launcher's whole job |
| `fs` / SD via stdio (`fopen`/`stat`/`mkdir` on `sdmc:/…`) | Read the module's `capture.log` as status evidence; write the launcher's own log. SD only — no NAND path is opened, read or written |
| `gfx` (`gfxInitDefault`, console on top screen, flush/swap, `gfxExit`) | The UI |
| `hid` (`hidScanInput`, `hidKeysDown`) | A / X / Y / START |
| `apt` (`aptMainLoop`) | The standard applet main loop a `.3dsx` runs under |

**The Luma relaxation this relies on:** on stock firmware, a homebrew
`.3dsx`'s exheader service-access list would gate whether it may
connect to `pm:app` at all. Under Luma3DS that gate is gone:
`lanes/s3-rosalina/ROSALINA.md` **Claim 3.3** — Luma's SM
(`sysmodules/sm/source/processes.c`, `doRegisterProcess`) explicitly
discards the `serviceAccessList` at process registration ("Service
access list checks removed for Luma3DS"), so **any** process that
registers with `srv:` can connect to any registered service by name,
regardless of its exheader service list. Getting a session can still
fail for other reasons (session limits — pm:app allows very few
sessions — or the service refusing), which is why the launcher checks
and displays the `pmAppInit` Result before offering Start/Stop, and
logs it. This launcher targets Nate's Luma-equipped consoles; on a
non-Luma setup `pm:app` access from a `.3dsx` is not expected to work,
and the launcher will say so via that Result code rather than fail
silently.

No other services are used: no `soc`, no `gsp` session beyond what
libctru's `gfx` init does internally, no NS, no AM — nothing is
installed, launched (other than the capture module itself, via
pm:app), or terminated (other than that same module, on X).

## 6. Files

Placed on the SD card by whoever packages this later (this lane staged
**no** test package):

| Path on SD | What |
|---|---|
| `/3ds/3dscapture-launcher/3dscapture-launcher.3dsx` | This launcher (SMDH embedded in the .3dsx) |
| `/3ds/3dscapture-launcher/launcher.log` | Created at runtime by the launcher; deleted with the folder |

Plus, already belonging to the capture module (not this launcher):
`/luma/sysmodules/00040130000CAA02.cxi`, `/3ds-capture/config.txt`,
`/3ds-capture/capture.log` (runtime-created).

**Removal of the launcher:** delete the folder
`/3ds/3dscapture-launcher/` from the SD card. Nothing was installed;
nothing else changes. (Removing the *module* is DESIGN.md §0.5's
procedure, unchanged.)

Source tree (this folder): `source/main.c`, `Makefile` (the spike's
devkitPro Makefile pattern, retargeted), `build.sh`, `LAUNCHER.md`.

## 7. Build

```
cd ~/workspace/3ds-capture/launcher && ./build.sh
```

`build.sh` sets `DEVKITPRO`/`DEVKITARM` (defaults `/opt/devkitpro`,
`/opt/devkitpro/devkitARM`) and runs `make` — the same pattern as
`~/workspace/3ds-capture/spike/`, building against the **installed**
devkitPro libctru (the local research copy at
`~/workspace/3ds-capture/research/libctru` was used for reference
only). `pmapp.h` in the installed libctru provides `pmAppInit`,
`PMAPP_LaunchTitle`, and `PMAPP_TerminateTitle` — no header or library
wall was hit. Clean rebuild produced no compiler warnings.

**Artifact (measured on this machine, 2026-12-11, after a clean rebuild):**

| | |
|---|---|
| Path | `~/workspace/3ds-capture/launcher/3dscapture-launcher.3dsx` |
| Size | **185,256 bytes** |
| SHA-256 | **`f238731a96f0eefb164cafa03b4badf84f09599a4f85331e8f33e57f31b30d05`** |

Sanity checks performed on the built ELF: the little-endian program ID
`0x00040130000CAA02` is present in the binary, and the expected strings
(`pm:app`, the `capture.log` / `launcher.log` SD paths, the `3DSCAP`
markers) are present.

## 8. What this does NOT prove

Nothing here has run on hardware. Unproven until a dev-unit run:
that `pmAppInit` succeeds from hbldr on Nate's Luma setup (Claim 3.3
says the ACL gate is gone; session limits are a separate question),
that `LaunchTitle` with flags 0 launches the `…caa02` CXI from SD as
`lanes/s3-launch/LAUNCH.md` Path D predicts, that the module then
stays resident across HOME/title switches (it is launched as a normal
process, not as an autoloaded dependency, so the dependency-termination
trap in LAUNCH.md §4.3 does not apply to it — but residency across a
full session is still a hardware observation, not a source reading),
and that `TerminateTitle` stops it cleanly. The first hardware run
should be on the **Mario-edition dev unit only** (DESIGN.md §0.6 /
§6.3 graduation rule), and its evidence is the pair of logs:
`/3ds/3dscapture-launcher/launcher.log` (what the launcher did and the
Result codes it got) and `/3ds-capture/capture.log` (what the module
said about itself).

## CIA build (hardware round 3)

`launcher/build.sh` also builds `3dscapture-launcher.cia` from the same
ELF via `launcher/cia/build_cia.sh` (makerom + bannertool, built from
https://github.com/carstene1ns/3ds-bannertool). Own title ID
`000400000CAA3000` (UniqueId 0xCAA30), an ordinary SD application; the
module keeps `00040130000CAA02`. Banner art and sound are original
(`cia/gen_assets.py` draws them); the icon is the devkitPro default from
the 3dsx SMDH. As a CIA it returns to the HOME Menu by itself 1.5 s after
a successful Start (A) or Stop (X), so the module can be started without
the Homebrew Launcher. The SD package puts it at
`cias/3dscapture-launcher.cia` (install with FBI).
