# CODE AUDIT — 3DS Capture, ROUND 3 (Shift 2 signing audit)

Format, classification key, and method follow AUDIT-1.md (rounds 1–2):
every changed file read in full; mechanical sweeps for services/svc
calls, file paths, write destinations, and NAND/archive/AM/FIRM/title
identifiers; binary facts taken from the built binary via the vendored
ctrtool, never from source or lane claims. No audited tree was modified.

## Binary evidence — module-stream/3dscapture.cxi (this round)

- SHA-256 re-verified: `614e4def9f9d7bd157d44a8adb37c7edebfc46f9a75b4de3e315473709ab6965`
  (388,096 B) — matches HARDENING.md §5 exactly.
- ctrtool (vendored, run this round): **Service access exactly
  `srv:`, `fs:USER`, `soc:U`** — no APT, no hid (§9.5 standing control
  point intact); **FS access `0x0000000000008080`** = Direct SDMC +
  Direct SDMC (Write Only) only; Accessible Savedata Ids: None;
  Savedata size 0; system savedata ids 0; Arm9Capability:
  UseDirectSdmc only; Allowed interrupts: none. Syscall allowlist
  (37 entries) contains no filesystem/title/FIRM operation.
- `stream.rsf` matches the exheader exactly (same 3 services,
  DirectSdmc + DirectSdmcWrite, SaveDataSize 0KB).
- `verify_cxi.py`: PASS. BSS 0x13A1A0 = 1,289,760 B — matches B3's
  accounting (total 1,401,144 / 1,572,864 ceiling, headroom 171,720 B);
  the boot MEM line in main.c:383–384 was updated to 1401144 to match.

## Tree 1 — module-stream/ (B1 + B3 changes)

- **Governor extraction (B1):** `governor.c/.h` are pure logic — no
  includes beyond governor.h/stddef, no service, file, or allocation
  call. `main.c` governor_tick only measures (tick, ring/lock reads)
  and feeds it. Send-latency origin stamped in net.c ring enqueue.
  No §0 surface added. CLEAN.
- **probe.c rate limit (B1, superseded by B3's port):** final file is
  **byte-identical to spike2-disc's FIX-C2a probe.c** — verified by
  hash this round (both `29ea548d…`; probe.h also identical,
  `bb4e6d41…`). 32-slot per-IP limiter, 50 ms, drain capped at
  `PROBE_POLL_MAX_PACKETS` 16/call, limiter checked only after packet
  validation. B1's 8-slot/`svcGetSystemTick` version no longer exists
  in the tree; the supersession is disclosed in HARDENING.md §4. The
  ported clock is `clock_gettime(CLOCK_MONOTONIC)` (fallback
  `time(NULL)`) — no new service; B3's +5,560 B library statics are
  accounted in the BSS total above. CLEAN.
- **enc_ms telemetry (B1):** encode.c accumulates whole-frame wall
  ticks into `g.enc_ms_sum/enc_frames`; main.c STATS reports the real
  average (the Round-2 §4 hard-coded-0 deviation is closed). RAM
  counters only. CLEAN.
- **Config parser rewrite (B3):** main.c:99–306 (config section).
  Strict digit-by-digit parser (no atoi — F2/F7), 16,384 B whole-file
  read with truncation warn + complete-lines-only (F1), 16-warning
  store + suppressed-count summary (F3), real line numbers (F4), BOM
  skip (F5), last-good-wins for every key incl. screens (F6),
  embedded-NUL warn (F8), ferror → read-error warn + defaults.
  Only file opened: `fopen("sdmc:/3ds-capture/config.txt","r")`
  (main.c:173). Static 16 KB buffer — no heap growth. CLEAN.
- **Error paths (B3):** net.c send failure/deadline → close client,
  clear ring, CLIENT_GONE (bounded 250 ms deadline loop); discovery
  loss → DEGRADED log once + 5 s-cadence `probe_init` retry, stream
  path independent (net.c:164–187); log_flush failure → handle closed
  and dropped, `g.log_write_failed` set, producers continue into the
  RAM ring only (main.c log_flush). All degrade, none exit/abort.
  CLEAN.
- **Encoder-wrapper error-code fix (B3):** the ONLY diff vs the
  Round-1-audited wrapper is jpeg_slice_encoder.c:120–131 — a short
  `jpeg_write_scanlines` now returns `JSLICE_ERR_FULL` when the dest
  overflow flag is set, else `JSLICE_ERR_LIB` (verified by diff this
  round). Error-code path only; destination still the fixed caller
  staging buffer, never grows; encode.c aborts + DROP_BEFOREs on any
  non-OK code. The 4:4:4 subsampling switch was NOT ported. CLEAN.
- **ALIGN-V2 (B3):** `PROBE_PROTOCOL_VERSION` is 2 in probe.h:41;
  net.c:152/180 pass the constant (no literal remains). CLEAN.
- Whole-tree placement: the only path strings in the tree are
  `sdmc:/3ds-capture/config.txt` (read), `sdmc:/3ds-capture/`
  (mkdir, main.c:368) and `sdmc:/3ds-capture/capture.log` (write,
  main.c:369). No other fopen/open/FSUSER/ARCHIVE identifier exists.

**Verdict: CLEAN.**

## Tree 2 — spike2-disc/ (FIX-C2a + v2 constant)

Source audit of probe.c/probe.h (the FIX-C2a file itself — same hashes
as Tree 1 above) and main.c's use of it: no file opened by probe.c at
all; sockets only, unicast reply to the prober's source address/port;
rate limiter + bounded drain as in Tree 1; `PROBE_PROTOCOL_VERSION 2`
(probe.h:41). main.c's only path remains
`sdmc:/3ds/witnesscast-spike/spike.log` (L38, fopen L113) — unchanged
from Round 1 Tree 3, which was CLEAN; its services remain the .3dsx
userland set audited there. **Verdict: CLEAN.**

## Tree 3 — spike2-full/ (SPIKE2-LOGFIX, diff-scope audit)

Scope confirmed: the only change is in `stream_frame()` in
spike2-full/source/main.c — `encTicks` captured once (L166),
`encMs` derived from it (L167), and `enc_ticks=%llu` appended to the
FRAME slog line (L191–192), exactly as LOGFIX.md's diff shows. DROP
and SEND-ERROR lines still use the same derived `encMs` and are
otherwise untouched; no new service, path, allocation, or write
destination (the log still goes to the Round-1-audited
`sdmc:/3ds/witnesscast-spike2-full/spike2.log`). Tick source is the
already-used `svcGetSystemTick()`. **Verdict: CLEAN.**

## Tree 4 — future module code: s2-convert/ + s2-convert565/

Audited as if merging tomorrow (capture_fb.c/.h, capture_fb565.c/.h).
§0 surface: **none** — no file I/O, no service name, no svc, no socket,
no dynamic allocation in either converter (grep-verified); the only
writes are into the caller's slice buffer and the 38,400 B static
checksum scratch already accounted in STREAM-IMPL.md; provider state
20 B static. §0-wise both are mergeable. Three pointer-practice notes,
merge-gating for the integration lane (NOT §0 violations, NOT
blocking this round's shipped trees):

- **N1 — unbounded stride, no source length in the seam.**
  `capture_fb_set_column_stride()` / `capture_fb565_set_column_stride()`
  accept any `stride_px >= 240` with no upper bound, and
  `set_source()` records no buffer length, so `capture_slice()`'s read
  offset `(x*stride + col_elem)*3` (resp. `*2`) is bounded only by the
  caller's discipline. Before merge, either cap the stride at a
  hardware-proven maximum or have the seam carry the source length
  and validate the maximum offset. Worst case today is an
  out-of-bounds read inside the module's own address space (crash /
  garbage frame — RAM only, no NAND path), which is why this is a
  note and not a §0 flag.
- **N2 — NULL output not guarded.** `capture_slice()` guards a NULL
  *source* (emits black) but not a NULL `rgb888_out`: both the black
  path and the conversion path write through it unchecked. Current
  caller (encode.c) always passes `g.slice_buf`, so this is latent;
  add the one-line guard at merge.
- **N3 — integration must honour `capture_init()`'s failure.**
  Both converters return −1 unless both screens are registered, by
  design so the supervisor parks inert — but the current call site,
  module-stream/source/main.c:397, discards `capture_init()`'s return
  (safe today only because capture_synth.c always returns 0). The
  integrating change must check the return and park on failure, or
  the converters' loud-failure design is void. Flagged now, per the
  brief, precisely so it is not discovered after merge.

**Verdict: CLEAN-WITH-NOTES (N1–N3 bind the future integration lane,
not these files' §0 posture).**

## Rulings on B3's reclassifications (HARDENING.md §2)

- **R1 (embedded-NUL warn counts) — ACCEPT.** B2's own results.tsv
  records the pre-fix behaviour as "bytes after NUL unreachable
  (C-string parser)" — i.e. silent loss, the F8 defect. The B3 brief
  explicitly requires the warning; parsed values are identical to
  B2's expectations in all three cases, only the warn count differs
  (+1 `embedded-nul`; `nul_in_value` additionally keeps its expected
  `port bad-value` warn). A warning on silently-truncated input is
  the hardened behaviour; B2's expectation, not the code, is what
  changes.
- **R2 (oversized_file_late_key) — ACCEPT.** This is the sensitive
  one, and B3 is right: B2's expected row (fps stays 30) is verbatim
  its own F1 finding — results.tsv annotates the case "late key
  silently lost (finding if fps stays 30)", and CONFIG-TESTS.md §F1
  lists the vanishing key as the defect. An expectation that encodes
  the defect cannot be the regression oracle for its own fix. With
  the 16 KB whole-file read the late key parses (port=1234, fps=20,
  0 warns) — that is F1 working, not a regression. The expectation
  must be updated to fps=20; the old expectation is retired, not
  preserved. (Had the fix instead preserved fps=30 to satisfy the
  test, the audit would have flagged the test as the defect's
  accomplice.)
- **R3 (quality clamp cases) — ACCEPT (as a doc mismatch, M3).**
  Code behaviour — out-of-range quality rejected to default 75 +
  warn — is unchanged from Shift 1, is consistent with every other
  key's bad-value handling in the rewritten parser (fps_cap's >30
  clamp is the pre-existing exception, not the rule), and is the
  conservative direction: a typo'd quality degrades to a known-good
  default with a visible warning rather than silently becoming a
  different quality the user did not write. ARCH §5's "clamped into
  range" wording is the outlier and belongs to the doc-fix lane (M3),
  as the brief assigned. No code change required; if Nate later rules
  clamp semantics govern, B3's flagged 3-line follow-up is the route.

## Placement sweep (all changed trees)

Grep over module-stream/source/, spike2-disc/source/,
spike2-full/source/, capture_fb.{c,h}, capture_fb565.{c,h} for
`nand|ctrnand|twlnand|firm|boot9|am:|ns:|AM_|NS_|title|extdata|
savedata|FSUSER|ARCHIVE_*` and every fopen/open/mkdir: **every hit
dispositioned** — "NAND" occurs only in comments asserting its
absence (probe.h:24, spike main.c headers); "title" hits are the
word in comments/identifiers unrelated to title services (none);
no FSUSER_* or ARCHIVE_* identifier exists in module-stream (stdio
on sdmc:/ paths only, confined by the 0x8080 exheader in any case);
spike trees keep their Round-1 sdmc:/ log paths only; converters
have zero hits. No changed tree writes — or can write — outside SD
paths.

## Signed verdict block

```
Auditor:        Lane B4 — §0 code audit, Round 3 (Shift 2 signing audit)
Date:           2026-12-11
Scope:          module-stream/ (B1 governor/probe/enc_ms + B3 parser,
                error paths, FIX-C2a port, ALIGN-V2, wrapper fix);
                spike2-disc/ (FIX-C2a + v2); spike2-full/ (LOGFIX
                one-change diff scope); s2-convert/ + s2-convert565/
                as future module code; B3 reclassifications R1–R3.
Method:         Full read of every changed file + diffs where lanes
                recorded them (wrapper diffed against the Round-1
                file; probe port verified byte-identical by SHA-256);
                placement sweep as above; module binary verified
                from the CXI via vendored ctrtool (sha 614e4def…,
                services srv:/fs:USER/soc:U, FS 0x8080, no APT/hid).
Verdicts:       module-stream/    CLEAN
                spike2-disc/      CLEAN
                spike2-full/      CLEAN (diff scope as briefed)
                s2-convert/       CLEAN-WITH-NOTES (N1–N3, future merge)
                s2-convert565/    CLEAN-WITH-NOTES (N1–N3, future merge)
Rulings:        R1 ACCEPT; R2 ACCEPT (expectation encoded the F1
                defect; update it to fps=20); R3 ACCEPT (M3 doc
                mismatch; reject-to-default + warn stands).
Flagged items:  none in any shipped tree. No NAND path, no non-SDMC
                archive, no AM/title/FIRM operation, no write outside
                sdmc:/, no APT/hid grant — in source or in the binary.

OVERALL:        CLEAN-WITH-NOTES
                (notes N1–N3 bind only the future converter
                integration; nothing blocks the Shift-2 trees or
                the 614e4def… module binary as built.)
```
