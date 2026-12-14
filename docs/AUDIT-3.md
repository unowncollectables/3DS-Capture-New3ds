# CODE AUDIT — 3DS Capture, ROUND 4 (Shift 2, Lane B4b): DSP-TAP PROBE VARIANT, DIFF-SCOPE §0 AUDIT

Scope: Test Package #4's binary was built after Audit Round 3, so it
does not ship unaudited. This round audits ONLY the delta: the
DSP-tap probe variant (`lanes/s2-audioprobe/module-probe-audio/`)
against the Round-1/2-audited original probe (`module-probe/`), its
built CXI as staged in `test-package-4/`, and the package itself.
Method follows AUDIT-1/2: the diff was run by this auditor, every
differing hunk dispositioned, binary facts taken from this auditor's
own ctrtool run on the staged CXI, never from lane claims. No audited
tree was modified.

## 1. Source diff — claim VERIFIED (and slightly stronger than claimed)

Full recursive diff of the two trees (excluding build outputs and
binaries): the ONLY source difference is `source/main.c`.
`Makefile`, `build.sh`, `probe.rsf`, `verify_cxi.py` are byte-identical
(SHA-256 checked; RSF `03e898a4…` in both). Every differing hunk:

- **H1 — header variant note** (variant lines 3–11, 9 lines):
  comment only, describes the variant and points at AUDIO-PROBE.md.
  No code. DISPOSITIONED: benign.
- **H2 — `BUILD_ID`** (line 46): `"probe-1"` → `"probe-1+dsp1"`.
  Log-tag string only; this is the Package #3/#4 log disambiguator.
  DISPOSITIONED: benign, intended.
- **H3 — the AUDIO PROBE STEP block** (lines 363–542, 180 lines,
  between explicit begin/end markers): the entire audio addition —
  `dsp_read_set()` + `audio_probe_step()`. Audited in §2 below.
  DISPOSITIONED: the one substantive hunk; read-only as claimed.
- **H4 — the call site** (lines 917–923): comment + one call,
  `audio_probe_step();`, placed after the original `PROBE VERDICT` /
  `SELFTEST` lines and `GSPGPU_ReleaseRight()`, before the Step 7
  park loop (verified in context). It does not feed the original
  verdict. DISPOSITIONED: benign, as claimed.

Strip test (this auditor): deleting H1/H3/H4 and restoring H2's value
reconstructs the original `main.c` **byte-identically** (diff exit 0).
The lane's "except one blank line" is the blank line at variant
line 542, inside the H3 insertion — i.e. the claim is conservative,
not wrong; there is no undisclosed fifth change. Line counts check:
986 − 790 = 196 = 9 + 180 + 7 added lines, BUILD_ID a substitution.

Non-source tree differences, dispositioned: `PROBE-IMPL.md` exists
only in the original (documentation, not shipped, not code); the
variant's `tools/` omits the two vendored tool .zips but its extracted
`ctrtool`/`makerom` binaries are hash-identical to the original's.

## 2. Read-only claim — VERIFIED in the added code

Every operation in H3, enumerated:

- `svcQueryMemory` on `0x1FF50000` / `0x1FF70000` — pure query,
  writes only to the module's own `MemInfo`/`PageInfo` stack structs.
- `svcInvalidateProcessDataCache(CUR_PROCESS_HANDLE, base, 0x8000)` —
  SVC 0x55, already in the probe's RSF/exheader syscall grant list
  (RSF line 66; exheader list includes 55). It discards cached copies
  so a cacheable mapping cannot fake a "static" result; it writes
  nothing to the region or anywhere else. Read-side operation,
  confirmed — and there is NO `svcFlushProcessDataCache` (the
  write-back direction) anywhere in the file.
- Two `memcpy` reads in `dsp_read_set()`: FROM `area + 0x7FFE`
  (frame counter, 2 B) and FROM `area + 0xA80` (output samples,
  640 B), INTO the module's own stack locals. The area pointer is
  `const volatile u8 *` and is never a write destination anywhere
  in the block; no other dereference of it exists.
- `svcSleepThread` (50 ms; 60 × 1 s), `linearAlloc`/`linearFree`
  (64 KiB, module's own pool, freed immediately), `checksum64`
  (pre-existing original-probe helper, unmodified), `log_line`
  (the probe's existing SD-log path — the only file write, to
  `sdmc:/3ds-capture/capture.log`, unchanged from the audited probe).
- No `dsp::DSP`, `csnd:SND`, or ndsp reference, no `LoadComponent`,
  no pipe access, no `svcControlMemory`/mapping call of any kind —
  the variant cannot create a mapping, only observe one the kernel
  already exposes.

**Gated discipline — confirmed.** `g_dsp_obs[i].readable` is set only
from `svcQueryMemory` success AND `state != MEMSTATE_FREE` AND
`perm & MEMPERM_READ`. `dsp_read_set()` is called only for areas
flagged readable (all three read sets), and the cache invalidate
lives inside `dsp_read_set()`, so it too runs only after the gate
passes. **Denial path — confirmed:** if neither area is
mapped+readable, the step logs `DSP VERDICT tap=DENIED
branch=C1-FAIL`, returns, and the module proceeds to its normal park
loop. No retry, no forced mapping, no fatal path; the audio step's
outcomes never feed the original verdict.

One inherent property, disclosed by the lane and confirmed here: if
the query reports mapped+readable but a read nonetheless faults, the
log ends at the last TRY line — the lane's branch table reads that as
the C1-FAIL branch. A fault would be inside the module's own process
(RAM only, no NAND path). This is the original probe's Step 4
discipline, not a new §0 surface. NOTE N1 (non-blocking).

## 3. Binary — staged CXI, this auditor's own ctrtool run

- Staged CXI SHA-256 re-verified: `e5fb817e52055dc6a8ddd09cc5691dc8
  6b8bdfba9606c280a40de768cb18d61b` (117,760 B), byte-identical to
  `module-probe-audio/probe.cxi`. Original probe CXI and Package #3's
  staged CXI both still hash `f2b9ccc6…` — Package #3 untouched.
- ctrtool (vendored, run this round on the staged CXI): **Service
  access exactly `srv:`, `gsp::Gpu`, `fs:USER`, `soc:U`** — no APT,
  no hid, no dsp, no csnd (§9.5 standing control point intact).
  **FS access `0x8080`** = Direct SDMC + Direct SDMC (Write Only)
  only. Program ID `00040130000caa01`, product code
  `CTR-CAPT-PROBE`, handle table 0x40, stack 0x8000, Memory Type
  BASE, runnable on sleep, Accessible Savedata Ids: None, Arm9
  capability UseDirectSdmc only, allowed interrupts none. Syscall
  allowlist identical to the original's (includes 0x02 QueryMemory
  and 0x55 InvalidateProcessDataCache; no filesystem/title/FIRM op).
- ctrtool dumps of original vs variant diffed by this auditor: the
  ONLY differences are the signature, exheader hash, ExeFS hash,
  section hash, and code sizes (text 0x177A0→0x17E68, ro
  0x15E0→0x19E8, bss 0x6088→0x6110) — exactly the lane's claim.
- `verify_cxi.py` on the staged CXI: **PASS** (this auditor's run).
- **String sweep of the staged binary** (`strings` + raw
  case-insensitive grep), every hit dispositioned:
  - `dsp`: hits ONLY in the variant's own `3DSCAP DSP …` log format
    strings and the `probe-1+dsp1` build tag. No `dsp::DSP` string
    exists (raw grep count 0).
  - `csnd`, `ndsp`, `nand`, `ctrnand`: **zero hits** (strings and
    raw grep; `csnd:SND` raw count 0).
  - `APT:S`/`APT:A`/`APT:U`/`hid:USER`/`hid:SPVR` strings ARE
    present — libctru's weak `__appInit` service-name table, present
    identically in the original audited probe CXI, and **not
    granted** in this exheader, so the attempts are denied and inert
    (the §9.5 control point, unchanged by this variant). NOTE N2
    (non-blocking; standing, previously dispositioned in §9.5).

## 4. Package — re-verified by this auditor

- `lanes/verifier/verify_package2.py` re-run by this auditor on both
  `test-package-4/sd/` (dir) and `test-package-4/test-package-4-sd.zip`:
  **PASS, zero warnings** on both (file set matches PLACEMENT.txt
  exactly; REMOVAL.txt a complete mirror plus the declared
  `3ds-capture/capture.log` extra; all paths SD-relative under
  allowed roots; no denied reference in paths, text, or binary
  strings).
- `PLACEMENT.txt`, `REMOVAL.txt`, and `config.txt` in Package #4 are
  **byte-identical to Package #3's** (diff exit 0 on all three); the
  zip entry lists are identical in shape (same 4 files + directory
  entries). Package #4 zip SHA-256 `305a0d36…` re-verified. Same
  program ID and same `/luma/sysmodules/3dscapture.cxi` path as #3 —
  #4 replaces #3, never co-installed, as TEST-CARD-04.md states;
  the card also names the Mario-edition dev unit only and excludes
  the red XL by name (§0.6 honoured).

## Signed verdict block

```
Auditor:        Lane B4b — §0 diff-scope audit, Round 4 (Shift 2)
Date:           2026-12-11
Scope:          module-probe-audio/ vs module-probe/ (source diff,
                every hunk); read-only discipline of the added audio
                block; test-package-4 staged CXI (sha e5fb817e…)
                via own ctrtool run + string sweep; package via own
                verify_package2.py re-run (dir + zip) and
                PLACEMENT/REMOVAL diff vs Package #3.
Method:         Full recursive diff; strip-reconstruction test
                (byte-identical); operation-by-operation read of the
                added block; ctrtool dump diffed against the original
                probe's dump; strings + raw grep sweep, all hits
                dispositioned.
Findings:       Diff claim VERIFIED — exactly the 4 named additions
                (header note, BUILD_ID, audio block, call site);
                the "one blank line" sits inside the block insertion;
                no fifth change. Read-only claim VERIFIED — query,
                cache-invalidate (read-side, SVC 0x55, pre-granted),
                memcpy FROM the region only; gated on
                mapped+readable; denial logs C1-FAIL and ends.
                Binary: services exactly srv:/gsp::Gpu/fs:USER/soc:U,
                FS 0x8080, no APT/hid/dsp/csnd grant. Package PASS.
Notes:          N1 — a faulting read despite a readable query report
                ends the log at the last TRY line (lane-disclosed,
                read as C1-FAIL; own-process RAM only).
                N2 — APT/hid name strings present via libctru
                __appInit, identical in the original probe, ungranted
                (§9.5 standing control point; not introduced here).
Blocking items: none. No NAND path, no non-SDMC archive, no
                AM/title/FIRM operation, no write outside sdmc:/,
                no new service grant — in the added source or in the
                binary.

OVERALL:        CLEAN-WITH-NOTES
                (N1–N2 are standing/disclosed properties, not
                defects; nothing blocks Test Package #4 as built.)
```
