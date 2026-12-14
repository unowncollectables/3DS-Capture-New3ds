# RE-STAGED — 2026-12-11

- **Reason:** lane SPIKE2-LOGFIX — one-line logging precision fix from lane G1's
  finding (`lanes/s2-ladder-model/CALIBRATION.md` §4). The spike2-full FRAME log
  line now appends `enc_ticks=%llu` (raw `svcGetSystemTick()` delta) alongside
  the integer `enc_ms`, so the ladder-model ARM11 factor calibration gets
  µs-precision encode times instead of ±4–12% quantised milliseconds.
  No behaviour change: same frames, same wire bytes, same log format apart
  from the appended field. `spike2.log` name/path unchanged; TEST-CARD-02.md
  steps unchanged, so the card was not edited.
- **New .3dsx sha256:** `dd9df11b37e81009ed0fbd57471f1b9fa90d0e81a9e186bc57bd6eb1d86ed497`
  (old: `59e8f601d848547589f9dc068cf7fc5c8f8d12bb88d1c85e4f2e069882c18dd3`)
- **Zip sha256:** old `94522be07a463acee06d9742899cad34bc2b66ed13ddfca562122c6fe991117a`
  → new `3b4acc7ec688c0a49a6a973949e532c09e53968b5e5a1414b85e41df3bcf43c8`
- **Verifier:** `lanes/verifier/verify_package2.py` — **PASS** (exit 0) on both
  the package dir (`sd/`) and the rebuilt zip, zero violations.
- Details: `lanes/s2-logfix/LOGFIX.md`.

---

## Addendum — 2026-12-12 (lane S5-LADDER-SIM-VIEWER, half-res viewer support)

- **Reason:** the packaged viewer (`pc/pc_viewer.py`) had a REAL defect
  against the half-res amendment (`lanes/s4-polish/PROTOCOL-AMENDMENT-HALFRES.md`
  §4/§7): its header validation only accepted the pinned full-res dims, so
  a legal half-res frame was a desync — demonstrated on the pre-fix copy:
  `DesyncError: top dims 200x120 != 400x240`. The module's half-res rungs
  (R5′–R7′) would have put the packaged viewer into a connect/desync loop.
- **Change (PC-side only; console binary and SD payload untouched):**
  `pc_viewer.py` now accepts exactly the four legal triples
  (0,400,240), (0,200,120), (1,320,240), (1,160,120); requires RES_HALF
  (flags bit 3) set iff half-res and slice_count 4 (half) / 8 (full);
  decodes half-res at native half size and upscales for display only
  (Pillow BILINEAR) to 400×240 / 320×240; and labels it honestly in the
  UI — per-screen label and window title show e.g.
  `top 200×120 half-res (upscaled to 400×240)` — never as native.
  Any other triple still desyncs, as before.
- **Fixed at the canonical source** `spike2-full/pc_viewer.py` and copied
  byte-identically to `spike2-full/build-out/pc_viewer.py` and this
  package's `pc/pc_viewer.py`.
- **pc_viewer.py sha256:** `21fd3365ca699dcf48537503579ea32c8593116332916890cd9976c8700db94b`
  → `b77e83b1836cb6e02f40431d2a203d7b6680e60b02381b3d11f2001d64d75d87`
- **.3dsx sha256:** unchanged `dd9df11b37e81009ed0fbd57471f1b9fa90d0e81a9e186bc57bd6eb1d86ed497`
- **Zip sha256:** rebuilt from `sd/`; byte-identical, unchanged
  `3b4acc7ec688c0a49a6a973949e532c09e53968b5e5a1414b85e41df3bcf43c8`
  (the zip contains only the SD payload; `pc_viewer.py` is not in it).
- **Verifiers:** `lanes/verifier/verify_package2.py` — **PASS** (exit 0) on
  both the package dir (`sd/`) and the rebuilt zip, zero violations;
  `tools/verify_package.py` — **PASS** (exit 0) on both.
- **Viewer tests:** packaged viewer's own `--selftest` PASS (20 full-res
  packets + CRC-corrupt drop + 6 half-res frames + 7 malformed triples
  rejected); lane cross-test (viewer core fed the simulator v2's real
  half-res stream) PASS — see
  `lanes/s5-ladder-sim-viewer/LADDER-SIM-VIEWER.md`.
- TEST-CARD-02.md unchanged: the console test itself is still the fixed
  full-res R2 spike; this addendum only fixes the PC viewer's handling
  of the future half-res stream.

---

## Addendum — 2026-12-12 (lane S5-FIX-PVIEWER, F-P1 + F-P2 viewer fixes)

- **Reason:** lane S5-VIEWER-CHAIN filed two honesty defects against the
  standalone viewer (`VIEWER-CHAIN.md` cases 9b/4b), handed off unfixed:
  **F-P1** — `read_frame` returned len-0 payloads without checking CRC,
  so a forged STREAM_END (CRC `0xDEADBEEF`) was accepted as a genuine
  console end; **F-P2** — the live `view()` counted no counter-gap
  drops, so a lossy stream looked like a clean slow one. Both
  reproduced against the pre-fix viewer by S5-FIX-PVIEWER before fixing
  (lane record: `lanes/s5-fix-pviewer/FIX-PVIEWER.md`).
- **Change (PC-side only; console binary and SD payload untouched):**
  (F-P1) `read_frame` now requires `payload_crc == crc32(b"") == 0`
  for a len-0 STREAM_END — any other CRC returns the packet as corrupt
  (`payload None`), matching the Witness's F-W1 behaviour; a genuine
  END is still accepted. (F-P2) `view()` now accounts every packet's
  counter at intake via the new `account_counter()` helper, matching
  `wcapture.CaptureCore._note_packet` exactly: per-screen expected
  counter, gap `(counter - last - 1) mod 2^32` counted when ≤ 2^31
  (larger = counter reset, not an avalanche), a CRC-corrupt packet
  spends its counter (no phantom gap), and the cumulative
  `dropped={0:…, 1:…}` is shown in the title beside `corrupt=`.
- **Fixed at the canonical source** `spike2-full/pc_viewer.py` and copied
  byte-identically to `spike2-full/build-out/pc_viewer.py` and this
  package's `pc/pc_viewer.py`.
- **pc_viewer.py sha256:** `b77e83b1836cb6e02f40431d2a203d7b6680e60b02381b3d11f2001d64d75d87`
  → `db2610434c070e1324d980ab3d38ca8cf9f49a1f0dcf58ca2157a6fb8f3e3516`
- **.3dsx sha256:** unchanged `dd9df11b37e81009ed0fbd57471f1b9fa90d0e81a9e186bc57bd6eb1d86ed497`
- **Zip sha256:** unchanged
  `3b4acc7ec688c0a49a6a973949e532c09e53968b5e5a1414b85e41df3bcf43c8`
  (the zip contains only the SD payload — entries verified:
  `3ds/witnesscast-spike2-full/witnesscast-spike2-full.3dsx`,
  `PLACEMENT.txt`, `REMOVAL.txt`; `pc_viewer.py` is not in it, so the
  zip file itself was not rebuilt or replaced).
- **Verifiers:** `lanes/verifier/verify_package2.py` — **PASS** (exit 0)
  on both the package dir (`sd/`) and the zip, zero violations;
  `tools/verify_package.py` — **PASS** (exit 0) on both.
- **Viewer tests:** `--selftest` PASS on canonical and both copies,
  extended with regression cases for both defects (F-P1: forged END
  rejected as corrupt, genuine END accepted, framing intact — 3 checks;
  F-P2: known gap of 3 reports `dropped={0: 3, 1: 0}` exactly, plus
  corrupt-spends-counter, counter-reset and 2^32-wrap rules — 4 checks),
  on top of the existing 20 full-res packets + CRC-corrupt drop +
  6 half-res frames + 7 malformed triples. S5-VIEWER-CHAIN's wire
  captures also replay clean against the fixed viewer (pinned session
  counts {0:205, 1:30} + genuine END, dropped 0; gap variant dropped
  exactly {0:3}; forged END from the real capture rejected, corrupt=1;
  halfres_a counts {0:166, 1:35}, dropped 0).
- TEST-CARD-02.md unchanged: the console test is untouched; this
  addendum only fixes the PC viewer's honesty about STREAM_END and
  dropped frames.
