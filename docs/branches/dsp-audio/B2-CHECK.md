# B2 CHECK — executed early (Shift 7, Lane B, 2026-12-13)

**Question (from `lanes/s6-audio/AUDIO-DESIGN.md` §8.3, blocker B2):**
does the streaming module's exheader kernel-capability list include
`svcQueryMemory` and `svcInvalidateProcessDataCache` — the two SVCs
the DSP audio tap needs?

**Method:** read the build source of truth (`module-stream/stream.rsf`,
SystemCallAccess) and cross-check the probe2 RSF, whose audited
binaries carry both. (ctrtool's `-i` output on this vendored build
does not print SVC names, so the RSF + makerom's deterministic
RSF→exheader mapping is the evidence; an audit lane re-verifying
from the binary should dump the kernel-capability descriptors
directly.)

## Result

| SVC | Number | In `stream.rsf`? | In `probe2.rsf`? |
|---|---|---|---|
| `QueryMemory` | 2 | **YES** (`QueryMemory: 2`) | yes |
| `FlushProcessDataCache` | 84 | **NO** | yes (`FlushProcessDataCache: 84`) |
| `InvalidateProcessDataCache` | 85 | **NO** | yes (`InvalidateProcessDataCache: 85`) |

**B2 answer: the check FAILS in part.** The tap as designed in
AUDIO-DESIGN §4 (counter poll + `InvalidateProcessDataCache` before
each copy) cannot run under the streamer's current exheader: the
invalidate SVC is not in its capability list. Per AUDIO-DESIGN §9
step 2, this means: **stop — adding SVC capabilities 84/85 to
`stream.rsf` is an exheader change and goes to Nate as a C2-class
grant decision before any audio build.** It is not assumed, not
smuggled into any pre-build in this lane, and no artifact in
`s7-branches/` contains it.

One nuance for the decision packet: the probe's DSP step calls
`svcInvalidateProcessDataCache(CUR_PROCESS_HANDLE, area_pa, 0x8000)`
on the DSP *physical* area addresses — in the sysmodule vehicle
that call's addressing is part of what the qualifying probe run
(B3) would have proven. The decision ask is therefore exactly:
"add FlushProcessDataCache: 84 and InvalidateProcessDataCache: 85
to the streamer's SystemCallAccess" — two lines, named, nothing
else.
