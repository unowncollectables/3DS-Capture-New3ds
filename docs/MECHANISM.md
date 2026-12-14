# 3DS Capture — Lane S4-MECH: Source Proof for the Option B Launch Mechanism

**Decision being proven:** Option B, decided by Nate on 2026-12-11 at
23:30 EST — the streamer keeps its own identity, is started by **one
launcher tap per boot**, and **nothing stock is replaced, shadowed, or
patched**. "Starts by itself at power-on" is permanently off the
product's promise list (see `lanes/s3-fallback/DECISION-MEMO.md` §9 for
the decision text Nate chose from, and `DESIGN.md` §9.9(a) for the
recorded amendment).

**Method:** every citation below was **independently re-verified** in
this lane against the pinned sources — not copied from the coordinator's
notes or from `lanes/s3-launch/LAUNCH.md`. Where re-verification
disagreed with a prior claim, the disagreement is stated in place and
collected in §9.

**Pinned sources:**

| Source | Identity |
|---|---|
| Luma3DS | `~/workspace/3ds-capture/research/luma3ds/`, commit `78d2a27cc92220bde8365caa48e3291363f2e253` ("kext: fix tail call in KObjectMutex__Release") — re-confirmed with `git rev-parse HEAD` in this lane |
| libctru | `~/workspace/3ds-capture/research/libctru/` (`libctru/include/`, `libctru/source/`) |
| Our streaming module | `~/workspace/3ds-capture/module-stream/source/main.c` (+ `stream.h`, `net.c`, `encode.c`) |
| Prior lanes cited, not re-derived | `lanes/s3-rosalina/ROSALINA.md`, `lanes/s3-launch/LAUNCH.md`, `lanes/s3-fallback/DECISION-MEMO.md` |

**The mechanism in one line:** a `.3dsx` launcher, run once per boot,
calls `pm:app` `LaunchTitle` (flags = 0) for the novel sysmodule TID
`00040130000caa02`; PM asks the loader to register that TID; Luma's
loader — because the TID's high word is `0x00040130` and "Enable loading
external FIRMs and modules" is on — serves
`/luma/sysmodules/00040130000CAA02.cxi` from the SD card instead of
asking PXI:PM for a NAND title; PM reads the exheader from that CXI
file, creates the process, and `svcRun`s it. The module is **not** an
autoloaded dependency of anything, so nothing in PM's normal
application lifecycle ever terminates it. Sections 1–6 prove each link.

---

## 1. The loader serves a novel-TID SD CXI for any `0x00040130` launch

**Claim (coordinator fact 1): VERIFIED, with one line-range correction**
(the function starts at line 490, not ~498).

`sysmodules/loader/source/loader.c:490-535` — `RegisterProgram`:

```c
static Result RegisterProgram(u64 *programHandle, FS_ProgramInfo *title, FS_ProgramInfo *update)
{
    ...
    bool loadedCxiFromStorage = false;
    if (IsSysmoduleId(titleId) && CONFIG(LOADEXTFIRMSANDMODULES))      // :509
    {
        u64 tid2 = titleId & ~0xF0000000ull;                            // :510
        InvalidateCachedCxiFile();                                      // :514
        res = openSysmoduleCxi(&g_cached_sysmoduleCxiFile, tid2);       // :516
        if (R_SUCCEEDED(res))
        {
            *programHandle = SYSMODULE_CXI_COOKIE_MASK | (u32)tid2;     // :520
            g_cached_sysmoduleCxiCookie = *programHandle;
            loadedCxiFromStorage = true;
        }
    }
    if (!loadedCxiFromStorage)
    {
        TRY(PXIPM_RegisterProgram(programHandle, title, update));       // :529
        ...
    }
}
```

Point by point:

- **`IsSysmoduleId`** is exactly a high-word test —
  `loader.c:122-124`: `return (tid >> 32) == 0x00040130;`. Our TID
  `00040130000caa02` passes it. There is **no whitelist, no stock-TID
  table, and no check that the TID exists anywhere else** in this
  function.
- **The only config gate on this branch is
  `CONFIG(LOADEXTFIRMSANDMODULES)`** (`loader.c:509`). `PATCHGAMES`
  does not appear here (see §7(b) for what that means for the test
  card).
- **Media type is never consulted.** `title->mediaType` is not read
  anywhere in the non-HIO branch of `RegisterProgram`. The caller may
  pass `MEDIATYPE_NAND` (0) — the conventional value, and the value the
  dependency path hardcodes (`launch.c:164-167` in PM) — and the CXI
  branch fires identically. This is the load-bearing detail that makes
  a novel TID launchable at all: PM believes it is registering a NAND
  sysmodule; the loader substitutes SD bytes before PXI:PM is ever
  asked.
- **Fallback is only on open failure.** `PXIPM_RegisterProgram`
  (`loader.c:529`) runs only when `openSysmoduleCxi` failed
  (`loadedCxiFromStorage == false`). If our file is present and opens,
  the NAND path — and with it any NAND title-database presence
  requirement — is never reached. If our file is *absent*, registration
  falls through to PXI:PM, which will fail for a TID that exists in no
  NAND title database: the launch fails cleanly, nothing half-loads.
- **PM-side pre-step (new detail, not in the coordinator's facts):**
  PM's own `registerProgram` wrapper
  (`sysmodules/pm/source/info.c:10-32`) rewrites the TID on New 3DS
  before calling the loader: it first tries
  `(tid & ~N3DS_TID_MASK) | N3DS_TID_BIT` — i.e. `00040130200caa02`,
  with `N3DS_TID_MASK = 0xF0000000`, `N3DS_TID_BIT = 0x20000000`
  (`sysmodules/pm/source/util.h:12-13`) — and retries with the mask
  cleared if that fails. This does **not** change the filename the
  loader opens, because the loader clears the same mask itself before
  building the path (`loader.c:510`, and again in `openSysmoduleCxi`,
  §2). Either attempt names the same SD file.

**Conclusion §1:** for *any* launch request carrying a `0x00040130`
TID — from `pm:app`, from a dependency list, from NS — the loader
serves the SD CXI for that TID when the file exists and
`LOADEXTFIRMSANDMODULES` is on. No NAND title presence is required,
possible, or consulted.

---

## 2. The exact on-SD filename: `00040130000CAA02.cxi` (uppercase)

**Claim (coordinator fact 2): VERIFIED.**

`sysmodules/loader/source/patcher.c:564-572` — `openSysmoduleCxi`:

```c
Result openSysmoduleCxi(IFile *outFile, u64 progId)
{
    progId &= ~0xF0000000ull; // clear N3DS bit                        // :566
    char path[] = "/luma/sysmodules/0000000000000000.cxi";            // :567
    progIdToStr(path + sizeof("/luma/sysmodules/0000000000000000") - 2, progId); // :568
    FS_ArchiveID archiveId = isSdMode ? ARCHIVE_SDMC : ARCHIVE_NAND_RW; // :570
    return fileOpen(outFile, archiveId, path, FS_OPEN_READ);          // :571
}
```

- **Hex case: UPPERCASE.** `progIdToStr`
  (`sysmodules/loader/source/strings.c:3-11`) writes the hex digits
  backwards from the end of the template using
  `static const char hexDigits[] = "0123456789ABCDEF";` — uppercase
  `A`–`F`. Digits not overwritten remain the template's `0`s, so the
  result is always the full zero-padded 16 digits.
- **For our TID:** `00040130000caa02`, N3DS bit (bit 29) already clear,
  formats to exactly:

  ```
  /luma/sysmodules/00040130000CAA02.cxi
  ```

  Note `CAA` in uppercase — the TID as written in hex in documents
  (`…caa02`) and the filename differ in case.
- **Archive:** `ARCHIVE_SDMC` when Luma is in SD mode (`isSdMode`),
  which is the normal boot-from-SD configuration. (In the ctrnand-boot
  fallback configuration the same path would be looked up on
  `ARCHIVE_NAND_RW` — not our configuration, and not one the package
  targets; the test card should state "Luma booting from SD," which is
  Nate's existing setup.)
- **FAT case-insensitivity:** the SD card's filesystem is FAT, whose
  directory lookup is case-insensitive, so a file stored on the card as
  `00040130000caa02.cxi` (lowercase) would in practice also be found.
  That is a filesystem property, not a Luma guarantee, and this project
  does not rely on it: **packages ship the file under the exact
  uppercase name `00040130000CAA02.cxi`** that `progIdToStr` produces,
  so the name is correct on any filesystem, case-sensitive or not.

**Conclusion §2:** the Option B package's module file is
`/luma/sysmodules/00040130000CAA02.cxi`. This replaces the retired
`3dscapture.cxi` name and the retired `…caa01` TID everywhere
(`DESIGN.md` §9.9(a)–(b) already records both retirements; §0.4's file
table still shows the old name/TID and is owed a correction — see §8,
note under the candidate table).

---

## 3. PM `LaunchTitle`: the panic check passes, and a second launch is idempotent

**Claim (coordinator fact 3): VERIFIED.**

`sysmodules/pm/source/launch.c:330-395` — `LaunchTitle` (the function
behind `pm:app` command 1, dispatched at
`sysmodules/pm/source/pmapp.c:29-33`).

### 3.1 The panic check

`launch.c:343-350`:

```c
u32 tidh = (u32)(programInfo->programId >> 32);
u32 tidl = (u32)programInfo->programId;
u32 coreVer = OS_KernelConfig->kernel_syscore_ver;
if (coreVer == 2 && (tidh == 0x00040030 || tidh == 0x00040130) && (tidl & 0xFF) != coreVer) {
    // Panic if launching SAFE_MODE sysmodules or applets …
    panic(4);
}
```

For `00040130000caa02`: `coreVer == 2` (NATIVE_FIRM), `tidh ==
0x00040130`, and `tidl & 0xFF == 0x02 == coreVer` — the condition is
false, **no panic**. This is the entire reason the TID ends in `02`:
the retired `…caa01` would have satisfied all three clauses and
panicked PM on the very first launcher tap (`LAUNCH.md` §4.4,
`DESIGN.md` §9.9(b)). Every stock sysmodule TID ends in `02` for the
same reason.

### 3.2 Already-running match: success + existing PID, no second copy

`launch.c:358-371`:

```c
FOREACH_PROCESS(&g_manager.processList, process) {
    if ((process->titleId & ~0xFFULL) == (programInfo->programId & ~0xFFULL)) {
        foundProcess = process;
        break;
    }
}
...
if (foundProcess != NULL) {
    foundProcess->flags &= ~PROCESSFLAG_AUTOLOADED;   // :367
    if (outPid != NULL) { *outPid = foundProcess->pid; }
    return 0;                                          // success
}
```

- A second tap on the launcher is **idempotent**: PM finds the running
  module, returns success (`0`) and its existing PID, and launches
  nothing. The launcher can therefore be written naively — "call
  LaunchTitle; success means it's running" — with no
  is-it-already-running probe of its own.
- The match masks off the low byte (`& ~0xFF`), so it is a
  same-module-family match; for our purposes the only process that can
  match `00040130000caa__` is our own module.
- Side effect to know about: the match **clears
  `PROCESSFLAG_AUTOLOADED`** on the found process (`launch.c:367`).
  For Option B this is a no-op — our module was never autoloaded
  (§5) — but it is one more reason a dependency-launched module
  (§8, candidate ii) behaves differently from a directly launched one
  if anything later LaunchTitles it.

### 3.3 Synchronous execution for flags = 0

`launch.c:372-395`: the asynchronous task-runner branch is taken only
for `PMLAUNCHFLAG_NORMAL_APPLICATION` launches without the debug-queue
flag. A sysmodule launch with **flags = 0** takes the synchronous
branch (`launchTitleImplWrapper` inline, :374), so the launcher's
`PMAPP_LaunchTitle` call returns only after the module is registered,
loaded, and `svcRun` — or after a real error the launcher can report.
The launcher gets a truthful success/failure answer on the tap.

---

## 4. `launchTitleImpl`: exheader from the CXI file, core_version = 2, flags = 0 → `svcRun`, no NAND database anywhere

**Claim (coordinator fact 4): VERIFIED.**

`sysmodules/pm/source/launch.c:192-291` — `launchTitleImpl`, reached
from `LaunchTitle` via `launchTitleImplWrapper` (`launch.c:293-318`):

1. **Launch-prevention check** — `launch.c:201`:
   `isTitleLaunchPrevented(programInfo->programId)` — see §7(c); it
   does not affect our TID.
2. **Registration** — `launch.c:219`:
   `TRY(registerProgram(&programHandle, programInfo, programInfoUpdate));`
   This is PM's wrapper (§1, `info.c:10-32`) → the loader's
   `RegisterProgram` (§1) → our SD CXI, yielding the cookie handle
   `SYSMODULE_CXI_COOKIE_MASK | (u32)tid`.
3. **Exheader read — from the CXI file** — `launch.c:221-223`:

   ```c
   u32 coreVer = OS_KernelConfig->kernel_syscore_ver;
   res = LOADER_GetProgramInfo(exheaderInfo, programHandle);
   res = R_SUCCEEDED(res) && coreVer == 2 && exheaderInfo->aci.local_caps.core_info.core_version != coreVer
       ? (Result)0xC8A05800 : res;
   ```

   On the loader side, `GetProgramInfoImpl`
   (`sysmodules/loader/source/loader.c:315-342`) sees the cookie
   handle and takes its first branch: it (re)opens the CXI via
   `openSysmoduleCxi` (`loader.c:326`), reads the NCCH header
   (`readSysmoduleCxiNcchHeader`, `patcher.c:574-578`) and the full
   exheader (`readSysmoduleCxiExHeaderInfo`, `patcher.c:580-587`) **from
   the file**, and returns it verbatim — no hbldr patching, no external
   exheader override, no sanitisation (see also `ROSALINA.md` Claim
   4.3). Two consequences:
   - The module's **exheader `core_version` must equal 2**, or
     `launchTitleImpl` fails the launch with `0xC8A05800` at
     `launch.c:223`. Our build already satisfies this: `stream.rsf`
     sets `CoreVersion: 2` (and `DescVersion: 2`).
   - Everything PM and the kernel later use — service list, kernel
     caps, memory type/region, resource-limit category — is whatever
     our CXI's exheader says (subject to the kernel accepting it at
     `svcCreateProcess`, `loader.c:471` in `LoadProcessImpl`). There
     is no second, NAND-side description of our title to disagree with
     it.
4. **No-dependencies path for flags = 0** — `launch.c:250-257`: with
   `PMLAUNCHFLAG_LOAD_DEPENDENCIES` clear, `launchTitleImpl` calls
   **`loadWithoutDependencies`** (not `loadWithDependencies`). That
   function (`launch.c:19-103`) calls `LOADER_LoadProcess`, registers
   the process with FS:REG and SRV:PM, applies the exheader's
   resource-limit category, affinity and ideal processor — and sets
   **no `PROCESSFLAG_AUTOLOADED`** (see §5).
5. **`svcRun`** — `launch.c:275-283` (tail of `launchTitleImpl`): the
   process is started with `svcRun(process->handle, &si)` using the
   exheader's priority and stack size. Because flags = 0 lacks
   `PMLAUNCHFLAG_NORMAL_APPLICATION`, the process is **not** recorded
   as `g_manager.runningApplicationData` and no application
   notification (`0x10C`) is published. To PM, our module is a plain
   background process, not "the running app" — the fact §5's lifetime
   proof stands on.
6. **No NAND title-database check exists in this path.** Reading the
   full chain — `LaunchTitle` → `launchTitleImplWrapper` →
   `launchTitleImpl` → PM `registerProgram` → loader `RegisterProgram`
   → `LOADER_GetProgramInfo` → `LOADER_LoadProcess` — the only
   storage-touching operations are the loader's SD CXI opens (§§1–2).
   No title-database (`dbs/`) lookup, no AM call, no "is this title
   installed" query appears anywhere in it. (Contrast: an ordinary
   application's launch is meaningful only because AM/FS can resolve
   its content; a sysmodule-cookie program handle bypasses that
   machinery entirely, by construction of the cookie branch.)

**Conclusion §4:** with a well-formed CXI (core_version 2) at the §2
path and `LOADEXTFIRMSANDMODULES` on, a flags=0 `LaunchTitle` of
`00040130000caa02` runs our module end-to-end from SD bytes alone.

---

## 5. Lifetime: a directly launched module survives launcher exit, HOME, and application launches/terminations

**Claim (coordinator fact 5): VERIFIED.** This is the property that
makes Option B a product rather than a ritual that has to be repeated
per game (and the property candidate (ii) in §8 lacks).

The flag definitions are in
`sysmodules/pm/source/process_data.h:11-16`
(`PROCESSFLAG_AUTOLOADED = BIT(3)`).

### 5.1 `AUTOLOADED` is set in exactly one place — and Option B never goes there

A full-tree grep of `sysmodules/pm/source/` for
`PROCESSFLAG_AUTOLOADED` returns exactly four uses:

| Site | Effect |
|---|---|
| `launch.c:170` | **Set** — inside `loadWithDependencies`, on each dependency process after it is launched: `process->flags |= PROCESSFLAG_AUTOLOADED \| PROCESSFLAG_DEPENDENCIES_LOADED;` |
| `launch.c:367` | **Cleared** — on the already-running match in `LaunchTitle` (§3.2) |
| `process_data.c:64` | Read — `ProcessData_Incref` only refcounts autoloaded processes |
| `termination.c:27` | Read — `terminateUnusedDependencies` skip test (§5.2) |

`loadWithoutDependencies` — Option B's path (§4, step 4) — never sets
it. **Our module's flags therefore never contain `AUTOLOADED`, for its
whole life.**

### 5.2 The dependency reaper skips non-autoloaded processes

`sysmodules/pm/source/termination.c:20-58` —
`terminateUnusedDependencies`:

```c
FOREACH_PROCESS(&g_manager.processList, process) {
    if (process->terminationStatus != TERMSTATUS_RUNNING || !(process->flags & PROCESSFLAG_AUTOLOADED)) {
        continue;                       // :27-29 — not autoloaded ⇒ untouchable here
    }
    ...
}
```

It is called from exactly the places that end other processes'
lifetimes:

- `listAndTerminateDependencies` / `terminateProcessImpl`
  (`termination.c:60-84`): when a process that had dependencies loaded
  terminates, PM lists *its* dependencies and reaps the ones no other
  running process still lists. Our module is in **nobody's** dependency
  list (no title's exheader names a novel TID — `LAUNCH.md` §4.3) and
  is not autoloaded, so it is skipped twice over.
- When the **launcher** (a `.3dsx` under hbldr, or any app) exits or is
  replaced by a game launch, the termination machinery runs against
  the *launcher application's* process record and its dependencies.
  Our module is neither.

### 5.3 `TerminateApplication` kills only the application

`sysmodules/pm/source/termination.c:223-252` — `TerminateApplication`
(the `pm:app` command behind every HOME "close this software" and
every application switch):

```c
if (g_manager.runningApplicationData != NULL) {
    terminateProcessImpl(g_manager.runningApplicationData, exheaderInfo);
}
```

It touches `runningApplicationData` and — via `terminateProcessImpl` —
that application's autoloaded dependencies. Our module is not
`runningApplicationData` (§4, step 5) and is not an autoloaded
dependency (§5.1). **Starting a game, closing a game, and returning to
HOME therefore never terminate the streamer.** It is present in HOME
before the tap only in the trivial sense that it isn't running yet;
from the tap onward it is present in HOME, in applets' host session,
and inside every title, for the rest of the session — which is exactly
the session shape Nate accepted in the Option B decision text
(`DECISION-MEMO.md` §9).

### 5.4 The complete list of ways the module dies

From the same sources, exhaustively:

1. **Explicit termination:** `PMAPP_TerminateTitle(our TID, …)` /
   `PMAPP_TerminateProcess(pid, …)` (`pmapp.c` commands 4/5 →
   `TerminateProcessOrTitle`, `termination.c`) — i.e. a deliberate
   "stop capture" action, ours to expose in the launcher/viewer if
   wanted. The notification mechanics of this path are §7(a).
2. **Reboot / firmlaunch:** `PrepareForReboot` (`termination.c`,
   `pm:app` command 6) sets `preparingForReboot` and runs
   `terminateAllProcesses`, which sends the termination notification
   to **every** non-KIP process not in the caller's dependency list —
   ours included. A reboot ends the session by definition; Option B's
   "one tap per boot" is precisely the re-launch after this.
3. **Its own exit:** the module returning from `main()` / calling
   `svcExitProcess` — under its own control (§7(a)).
4. **A crash of the module itself**, or a PM panic caused by something
   else — failure modes, not lifecycle events; §0.3's answer to them
   is unchanged (delete the SD files, reboot, stock console).

Nothing else in PM terminates a running, non-autoloaded,
non-application process. Sleep/wake does not appear in the termination
machinery at all, and our exheader declares `RunnableOnSleep: true`
(`stream.rsf`), matching the stock sysmodule posture.

**Conclusion §5:** one tap per boot is *sufficient* — not one tap per
game, not one tap per HOME visit. The module, once launched, is
session-resident.

---

## 6. The launcher's client surface: libctru `pm:app`

**Claim (coordinator fact 6): VERIFIED.**

`research/libctru/libctru/include/3ds/services/pmapp.h` declares, and
`research/libctru/libctru/source/services/pmapp.c` implements:

| API | pm:app command | Use in Option B |
|---|---|---|
| `pmAppInit()` / `pmAppExit()` | — (opens `pm:app` via `srvGetServiceHandle`, `pmapp.c`) | Launcher session setup/teardown |
| `PMAPP_LaunchTitle(const FS_ProgramInfo *programInfo, u32 launchFlags)` | command `0x1` (`pmapp.c`: IPC header `0x10140`, copies `FS_ProgramInfo` into `cmdbuf[1..4]`, flags into `cmdbuf[5]`) | **The tap.** Caller fills `programInfo.programId = 00040130000caa02`, `programInfo.mediaType = MEDIATYPE_NAND` (0; ignored by the loader for sysmodules, §1, but the conventional value), `launchFlags = 0` |
| `PMAPP_TerminateTitle(u64 titleId, s64 timeout)` | command `0x4` | Optional "stop capture" in the launcher |
| `PMAPP_TerminateProcess(u32 pid, s64 timeout)` | command `0x5` | Alternative stop, by the PID a previous `LaunchTitle`… (note: libctru's `PMAPP_LaunchTitle` does not return the PID PM produces; PID-based stop is available if the launcher ever needs it via other PM queries — the TID form above is the natural one) |

**Service-ACL reachability:** on stock firmware, a `.3dsx`'s exheader
service list would gate whether it may open `pm:app` at all. Under
Luma it does not: Luma's SM discards the service-access list at process
registration for **every** process —
`sysmodules/sm/source/processes.c:25-28` (`doRegisterProcess`:
`"(void)serviceAccessList; // Service access list checks removed for
Luma3DS…"`) — as established in `lanes/s3-rosalina/ROSALINA.md`
**Claim 3.3**, cited here rather than re-derived. Getting a *session*
can still fail for ordinary reasons (e.g. `pm:app`'s small session
limit — 3dbrew notes max three sessions across `pm:app`+`pm:dbg`,
`LAUNCH.md` §3), so the launcher must open its session, launch, and
close promptly rather than holding `pm:app` open; that is a launcher
coding rule, not a mechanism risk.

**Launcher shape:** an ordinary libctru `.3dsx` (Homebrew Launcher),
files under `/3ds/` on SD, nothing installed. The 3dsx route's known
limitation — hbldr overwrites a 3dsx's own dependency list
(`sysmodules/loader/source/hbldr.c:227-262`, `hbldrPatchExHeaderInfo`
zeroes `sci.dependencies` and writes only stock UIDs) — is irrelevant
here: Option B needs the launcher to declare **no** dependencies; it
issues one explicit IPC call instead. (That same overwrite is what
closes the 3dsx variant of candidate (ii), §8.)

---

## 7. Gaps closed in this lane

### 7(a). Termination notification `0x100`: the module must listen for it itself — and as currently built, it doesn't yet

**How PM terminates a process politely.** `TerminateTitle` /
`TerminateProcess` (and `terminateAllProcesses` on the reboot path)
do not start by killing. They call
`ProcessData_SendTerminationNotification`
(`sysmodules/pm/source/process_data.c:55-60`), which publishes
**srv notification `0x100`** to the target process
(`ProcessData_Notify(process, 0x100)` via `SRVPM_PublishToProcess`)
and marks it `TERMSTATUS_NOTIFICATION_SENT`. Then
`commitPendingTerminations` (`termination.c`) waits for the notified
processes to exit on their own until the caller's timeout; only
processes still in `TERMSTATUS_NOTIFICATION_SENT` at timeout are
force-killed with `svcTerminateProcess`. (A process whose notification
*pPublish* failed outright — `TERMSTATUS_NOTIFICATION_FAILED` — is
force-killed immediately.)

So handling `0x100` is **not required for the module to be
terminable** — PM's force-kill guarantees `TerminateTitle` works
against any process. It **is** required for the module to exit
*cleanly*: flush and close `capture.log`, close the listening socket
and any viewer session gracefully (so the viewer sees an intentional
end, not a dropped connection), and exit inside PM's timeout instead
of being shot at its expiry.

**What a libctru-built sysmodule does by default: nothing.** Verified
in the pinned libctru:

- The weak `__appInit` (`libctru/source/system/appInit.c:11-20`) runs
  `srvInit(); aptInit(); hidInit(); fsInit(); archiveMountSdmc();` and
  returns. It installs **no** notification handler and no exit loop.
  (`DESIGN.md` §9.5's standing note applies: under our exheaders the
  `aptInit`/`hidInit` attempts are denied and harmless; no future
  exheader may grant APT/hid.)
- `srvReceiveNotification` (`libctru/source/srv.c`) is a plain
  **blocking** IPC call (command `0xB`). Nothing in the CRT, in
  `srvInit`, or in any default thread calls it. The APT library's
  `aptMainLoop` pattern — the thing that makes ordinary *applications*
  appear to "handle termination automatically" — is an application-side
  convention built on APT, which a sysmodule neither has nor may be
  granted (above). **There is no default 0x100 handling to inherit.**
- Receiving `0x100` requires no subscription step for PM-published
  process notifications: PM publishes directly to the process handle
  (`SRVPM_PublishToProcess`); the process side only has to call
  `srvReceiveNotification` and act on ID `0x100`.

**What our module-stream does today: not enough — named gap.**
`module-stream/source/main.c`'s supervisor loop *intends* the watch —
its comment says "srv exit notification watch" — but the code is a
stub: it declares `u32 notId = 0;`, never calls
`srvReceiveNotification`, and ends with `(void)notId;`. Worse,
`g.shutdown_req` — the flag the supervisor, network, and encode
threads all honour (main loop: on `shutdown_req` it calls
`send_stream_end()`, sleeps 300 ms, breaks, closes the log, and
returns from `main()`) — is **never set anywhere** in the tree (grep
over `module-stream/source/`: reads only, in `main.c`, `net.c`,
`encode.c`). As built, the streaming module would ignore a
`TerminateTitle` until PM's timeout expired and then be force-killed:
terminable, but not clean, and the viewer's session would drop
unannounced.

**Required fix (small, and the shape is already built):** one
dedicated thread in the module blocking on `srvReceiveNotification`;
on notification `0x100`, set `g.shutdown_req = 1`. Every consumer of
that flag already exists. This is a **pre-hardware action item** for
the B package — the mechanism proof does not depend on it, but the
"stop capture" UX and clean reboot behaviour do, and the test card
should exercise `TerminateTitle` once the fix is in. Until then, the
honest statement is: *stop works by PM force-kill after its timeout;
clean stop is one thread away.*

### 7(b). Luma config flags the test card must require: `LOADEXTFIRMSANDMODULES` **only** — `PATCHGAMES` is *not* required for the CXI path

This determination **corrects** two prior lane statements
(`ROSALINA.md` Claim 4.5's "both must be enabled" and `LAUNCH.md`
§1.3/§5(c)'s "ship the test card with both ON"). The full loader
reading:

| Loader path | Gate | Source |
|---|---|---|
| `RegisterProgram` CXI branch (the branch that creates the cookie) | `LOADEXTFIRMSANDMODULES` **alone** | `loader.c:509` |
| `GetProgramInfoImpl`, cookie handle | **No config check at all** — first branch, reads the CXI and returns (`loader.c:319-342`) | `loader.c:315-342` |
| `loadCode`, cookie handle | **No config check at all** — first branch, reads code from the cached CXI file and returns before the patching code (`loader.c:163-183`) | `loader.c:156-183` |
| `GetProgramInfoImpl`, *non-cookie* exheader external load | `PATCHGAMES`, and then `LOADEXTFIRMSANDMODULES` for sysmodules ("Require both…", comment in source) | `loader.c:359-367` |
| `loadCode`, *non-cookie* code external load | Same both-flags pattern | `loader.c:188-196` |

The both-flags requirement is real — but it governs the
`/luma/titles/<TID>/` code/exheader **redirection** paths, which a
cookie-handle CXI process **never traverses**: both functions check
the cookie first and return before reaching the `PATCHGAMES` blocks.
Prior lanes read the both-flags comments and applied them to the CXI
path; the control flow does not support that reading.

**Test-card recommendation:** require **"Enable loading external
FIRMs and modules"** (`LOADEXTFIRMSANDMODULES`;
`arm9/source/config.c:865`) **ON** — it is the mechanism. **Do not
require "Enable game patching"** (`PATCHGAMES`; `config.c:866`):
turning it on is harmless for this launch (it changes nothing on the
cookie path), but requiring it would (i) state a dependency the source
does not have, and (ii) silently enable the unrelated title-patching
surface on the test console. The card should say: *PATCHGAMES may be
left wherever Nate already has it; the B package neither needs nor
changes it.* Also required, from §2: Luma booting in SD mode, and
Luma ≥ 13.0 for the CXI-substitution form itself (`LAUNCH.md` §3).

### 7(c). `isTitleLaunchPrevented`: the task's premise was wrong — it is not a config list — and it is still a non-issue for our TID

**Correction to the assigned premise.** The task asked this lane to
"confirm it's an empty-by-default Luma config list." It is not a list
at all in the pinned source. `sysmodules/pm/source/luma.c:44-49`:

```c
bool isTitleLaunchPrevented(u64 titleId)
{
    s64 numKips = 0;
    svcGetSystemInfo(&numKips, 26, 0);
    return numKips >= 6 && (titleId & ~(N3DS_TID_MASK | 1)) == 0x0004003000008A02ULL; // ErrDisp
}
```

It is a **hardcoded single-title check**: when Luma's kernel extension
is present (`numKips >= 6`, i.e. Rosalina exists as the 6th KIP), PM
refuses to launch exactly one title — the stock **ErrDisp applet**
(`0004003000008A02`, compared with the N3DS bit and the low bit masked
out) — because Luma/Rosalina supersedes its role. It is consulted once,
at `launch.c:201` at the top of `launchTitleImpl`, where a "prevented"
launch silently returns success-with-no-process.

For `00040130000caa02` the comparison is false by inspection (different
category high word, different UID), so **the conclusion the task
expected — non-issue — stands, but for a different reason**: not
"an empty list we happen not to be on," but "a one-title hardcoded
ErrDisp block we are not." Any future document that describes it as a
configurable list should be corrected; there is no user setting that
could add our TID to it.

---

## 8. Candidate table — every Option-B-shaped candidate against `DESIGN.md` §0.1 / §0.2 / §0.4

Clauses used, verbatim in substance:

- **§0.1** — SD-card only: entirely files on SD; zero NAND writes; zero
  FIRM changes; zero system-title installs/modifications; RAM-only at
  runtime.
- **§0.2** — rejected by name: (1) custom/modified system titles to
  NAND; (2) patched/custom FIRM; (3) replacing or patching stock
  sysmodules in place; (4) any ctrnand-resident Luma fork; (5) anything
  at the B9S level.
- **§0.4** — the package places exactly the listed files, no CIA
  anywhere, nothing in any other title's folder, no replacement copy of
  any stock file, no modification to Luma's own files/config. *(Any
  Option B package amends this table — new filename/TID per §2, plus
  the launcher's files — by a DESIGN.md update with Nate's knowledge
  before it ships, per §0.4's own rule. This lane does not edit
  DESIGN.md.)*
- **Product** — the Option B bargain as Nate accepted it: own identity,
  session-resident after one tap, HOME + every title, both screens;
  autostart (§4(a)) already surrendered by the decision itself and
  therefore scored as "accepted loss" only for candidate (i).

| # | Candidate | Mechanism (one line) | §0.1 | §0.2 | §0.4 | Product verdict |
|---|---|---|---|---|---|---|
| **(i)** | **`pm:app` LaunchTitle of novel-TID SD CXI from a `.3dsx` launcher** | Launcher `.3dsx` (§6) calls `PMAPP_LaunchTitle({00040130000caa02, MEDIATYPE_NAND}, 0)` once per boot; loader serves `/luma/sysmodules/00040130000CAA02.cxi` (§§1–2); PM runs it as a free-standing, non-autoloaded process (§§4–5) | **PASS** — CXI + launcher + config/log all SD files; zero NAND writes; nothing installed | **PASS** — implicates none of items 1–5; nothing stock is replaced, shadowed, or patched (the TID is novel; the stock module set is untouched) | **PASS with the standing §0.4 amendment** — file list gains the TID-named CXI and the launcher's `/3ds/` files; still no CIA, no other-title folders, no Luma-file modifications | **CHOSEN.** The only candidate that is simultaneously §0-clean and session-resident with its own identity. Accepted loss, per Nate's decision: no autostart — one tap per boot, permanently |
| (ii) | Dependency launch via a shipped CIA launcher app | A makerom-built CIA app whose exheader dependency list names `…caa02`; launching it (`LaunchApp` always sets `LOAD_DEPENDENCIES`, `launch.c:445-457`) makes PM launch the CXI as its dependency (`LAUNCH.md` §4.3) | **FAIL (partial)** — module is SD, but the trigger is an *installed title*; §0.1's "zero system-title installs" is not tripped (an SD app CIA is not a system title), yet the shape's centre of gravity is installation, not files | PASS on items 1–5 literally (no system title to NAND, no stock replacement) — the failure is §0.4/product, not §0.2 | **FAIL** — §0.4: "No CIA anywhere (nothing is installed)." A CIA launcher breaks the file-list contract outright and needs an uninstall story §0.5 does not have | **REJECTED — lifetime trap + ritual.** Dependency-launched processes are flagged `AUTOLOADED` (`launch.c:170`) and reaped by `terminateUnusedDependencies` (`termination.c:20-58`) when the declaring app terminates — and starting any game terminates the launcher app. The module would die at the first game launch, i.e. at the exact moment capture matters. Keeping it alive requires the launcher to remain the running application forever, which blocks all games. (The `.3dsx` variant of this candidate is additionally *impossible*: hbldr overwrites every 3dsx's dependency list with stock UIDs only, `hbldr.c:227-262`.) |
| (iii) | Applet-shaped resident program (`00040030…`) | Ship the streamer as an applet-category title and have NS/HOME launch it on demand | PASS on file placement alone (SD files, nothing installed in the .3dsx-like form) — placement is not where it fails | PASS literally (no rejected item implicated) | PASS with amendment, as (i) | **REJECTED — suspended/killed by design.** Applets are not residents: they are demand-launched by NS/HOME into the applet slot, suspended while an application runs, and terminated when the application session ends — the category exists for transient overlays (browser, Miiverse-class), not background services. It would be absent exactly while a game runs. It also inherits the §3.1 panic discipline (`tidh == 0x00040030` is the other half of the `panic(4)` check) for zero benefit. Wrong category for a session-resident module, by the platform's own lifecycle |
| (iv) | NTR-tradition launcher-injected per-title payload | A BootNTR-style launcher injects/hooks capture code into each title process as it starts (`DESIGN.md` §1.1) | PASS on placement (launcher + payload are SD files) | PASS literally — nothing stock replaced; injection is into *user* titles at runtime, which §0.2 does not name | PASS with amendment, as (i) | **REJECTED — no own resident identity, patches running titles, HOME-blind.** There is no streamer process: capture exists only inside an injected title, so (a) HOME menu and the boot-to-game path are never captured (the launcher itself must run first, from HOME, and injection is per-title thereafter); (b) compatibility becomes title-by-title — `DESIGN.md` §1.4.3/§7.1 reject exactly this model ("No per-title plugins or injection"); (c) the payload patches a running title's process, a runtime-modification posture Option B's "nothing patched" decision excludes in spirit and §7.1 excludes by name |
| (v) | 3GX plugin trigger | A `.3gx` plugin (Rosalina's `plg:ldr`) loaded into game processes, either as the capture code itself or as the trigger that calls `LaunchTitle` | PASS on placement (plugin files on SD under `/luma/plugins/`) | PASS literally | PASS with amendment, as (i) | **REJECTED as the mechanism — per-title, dies with the title.** The loader only offers plugins to application-category (`0x00040000`) processes at their creation (`loader.c` `LoadProcessImpl` plugin check); a plugin starts when its title starts, is mapped *into that title's process*, and dies when the title dies. It does not exist in HOME before a title launches, in applets, or in sysmodules (`LAUNCH.md` §4.5). As a *trigger* for candidate (i) it would work mechanically (a plugin may hold a `pm:app` session under Luma's ACL removal, §6) but strictly worse than the `.3dsx` tap: capture could not start until the first game launches, and HOME capture for that session's first HOME visit is lost. The `.3dsx` launcher dominates it on every axis |

**Note on §0.4 paperwork (applies to the chosen candidate):**
`DESIGN.md` §0.4 item 1 still names `3dscapture.cxi` /
`00040130000caa01` and claims boot-loading "because it sits in the
folder Luma scans" — all three elements superseded (by §9.9 and by
this proof). The B package must not ship until §0.4 is updated to list:
`/luma/sysmodules/00040130000CAA02.cxi`, the launcher's files under
`/3ds/`, and `/3ds-capture/config.txt` (+ runtime `capture.log`). That
edit is the coordinator's/Nate's, per this lane's no-edit instruction.

---

## 9. Re-verification scoreboard

| Coordinator fact | Result |
|---|---|
| (1) Loader `RegisterProgram` CXI-first, media type ignored, PXI fallback only on open failure | **VERIFIED** (function is `loader.c:490-535`; task's "~498" start was ~8 lines late — immaterial) |
| (2) `openSysmoduleCxi` path construction, N3DS bit cleared, SDMC in SD mode | **VERIFIED** (`patcher.c:564-572`); hex case resolved: **uppercase** (`strings.c:3-11`) → `00040130000CAA02.cxi` |
| (3) `LaunchTitle` panic condition; `…02` safe; already-running idempotence | **VERIFIED** (`launch.c:330-395`; panic at :344-350, match at :358-371) |
| (4) `launchTitleImpl`: exheader from CXI file, core_version = 2, flags=0 → `loadWithoutDependencies` → `svcRun`, no NAND DB check | **VERIFIED** (`launch.c:192-291`; loader cookie branch `loader.c:315-342`) |
| (5) Lifetime: `AUTOLOADED` only in `loadWithDependencies`; reaper skips non-autoloaded; `TerminateApplication` app-only | **VERIFIED** (grep-exhaustive for the flag; `termination.c:20-58`, `:223-252`) |
| (6) libctru `pm:app` surface; SM ACL relaxation per `ROSALINA.md` Claim 3.3 | **VERIFIED** (`pmapp.h`/`pmapp.c`; `sm/source/processes.c:25-28`) |
| (7a) Gap: `0x100` handling | **CLOSED — action item found:** no default libctru handling exists; module-stream's watch is a stub and `shutdown_req` is never set. Fix specified in §7(a) |
| (7b) Gap: required Luma flags | **CLOSED — prior lanes corrected:** `LOADEXTFIRMSANDMODULES` only; `PATCHGAMES` not required on the cookie path (§7(b)) |
| (7c) Gap: `isTitleLaunchPrevented` | **CLOSED — task premise corrected:** not a config list; a hardcoded ErrDisp-only check (`pm/source/luma.c:44-49`). Still a non-issue for `…caa02` (§7(c)) |

No coordinator fact (1)–(6) failed re-verification. The two
corrections are both in the gap items: (7b) refines what earlier lanes
(LAUNCH/ROSALINA) had stated about `PATCHGAMES`, and (7c) replaces the
task's own description of `isTitleLaunchPrevented`.

---

## 10. The chosen mechanism, and its residual risks

**Chosen mechanism.** Option B is implemented as a direct
`pm:app` `LaunchTitle`: once per boot, Nate opens a small `.3dsx`
launcher from the Homebrew Launcher and taps once; the launcher calls
libctru's `PMAPP_LaunchTitle` with program ID `00040130000caa02`,
media type NAND, and flags 0; PM — which never consults a title
database on this path — asks Luma's loader to register the TID, and
the loader, seeing a `0x00040130` sysmodule TID with "Enable loading
external FIRMs and modules" on, serves our own module's bytes from
`/luma/sysmodules/00040130000CAA02.cxi` on the SD card, a file whose
exheader (core_version 2) PM and the kernel consume verbatim; PM then
creates and `svcRun`s the process *without* the autoloaded-dependency
flag and *without* making it the running application, so it survives
the launcher's exit, every HOME visit, and every application launch
and termination for the rest of the session, ending only on an
explicit `TerminateTitle`/`TerminateProcess`, on reboot/firmlaunch, on
its own exit, or on its own crash — with nothing stock replaced,
shadowed, patched, or installed at any point, and removal still
exactly "delete the SD files and reboot."

**Residual risks (honest list):**

1. **Hardware-unproven until the B package runs.** Every claim above
   is a source proof against Luma commit `78d2a27c`. No part of the
   Option B chain — launcher tap → cookie registration → CXI exheader
   → `svcRun` → session residency — has executed on a console. The
   first dev-unit run is the proof's empirical half; a no-log or
   launch-error result there would be new evidence, not a paperwork
   problem.
2. **Luma version drift.** The proof pins one commit. The CXI form
   requires Luma ≥ 13.0 (`LAUNCH.md` §3); a future Luma that changed
   `RegisterProgram`, the cookie scheme, or SM's ACL removal would
   require re-verification of §§1, 4, 6 against the new source before
   the package is used with it.
3. **Clean-stop gap (§7(a)).** Until the `srvReceiveNotification`
   thread is added, `TerminateTitle` works only via PM's
   timeout-then-force-kill. Not a launch risk; a polish/correctness
   debt with a named, small fix.
4. **`pm:app` session contention.** `pm:app` allows very few
   concurrent sessions (3dbrew: three across `pm:app`+`pm:dbg`). A
   launcher that holds its session, or a tap attempted while other
   tooling holds sessions, can fail the open — the launcher must
   open → launch → close, and report failure plainly so a re-tap is
   the obvious remedy (re-taps are safe: §3.2 idempotence).
5. **The §0.4 amendment is still owed.** The mechanism is §0-clean;
   the *document* listing the package's files is not yet updated
   (§8 note). Shipping before that update would violate §0.4's own
   update-first rule even though the files themselves are compliant.
6. **Capture itself is out of scope here.** This document proves the
   module *starts and stays*. Whether it can read the framebuffers
   from this position is the separate, already-laned question
   (`ROSALINA.md` §6, the path-battery probe) — a launched, resident
   module that cannot capture would still need its own verdict, and
   nothing in this proof should be quoted as evidence about capture.

*End of MECHANISM.md — Lane S4-MECH. No other file was edited by this
lane; in particular DESIGN.md is untouched, as instructed.*
