# AUDIO-PROBE.md — DSP-Tap Probe Variant (Shift 2, Lane AUDIO-PROBE-BUILD)

**Status: BUILT + verified on PC + staged as Test Package #4. NOT run on any console.**
The hardware run is Nate's, on the Mario-edition dev unit only (DESIGN §0.6; red XL excluded by name on the test card).

**Design source:** `../s2-audio/AUDIO-FEASIBILITY.md` (lane D3) — verdict FEASIBLE-WITH-CONDITIONS; this variant exists to retire condition **C1**, the gating unknown: *can a standalone sysmodule process, with no new service grants and without owning the DSP, read the DSP shared-memory output region read-only?* It implements D3 §7's "smallest probe" steps 1, 2, 4 and 5 (step 3's sound-off contrast and step 6's ears verdict are carried by the test card — see §4 below).
**Vehicle:** a copy of the Phase 1 probe tree (`module-probe/`), staged at `lanes/s2-audioprobe/module-probe-audio/`. The shipped probe in Test Package #3 is untouched (hashes in §5 prove it).

---

## 1. What the variant does, step by step

The original probe sequence (Steps 0–6, verdict Step 8, park loop Step 7) runs **unchanged**. One addition — the **AUDIO PROBE STEP** — runs once, after the original `PROBE VERDICT` / `SELFTEST` lines are logged and before the park loop. It does not feed the original verdict. Its log lines are all prefixed `3DSCAP DSP`. The boot line's build tag is `probe-1+dsp1` so a Package #4 log can never be confused with a Package #3 log (`probe-1`).

The audio step, in order (every attempt emits its TRY line before it runs and its result line after, the probe's existing discipline — a fault self-localises to the last TRY line):

1. **Header line** — `try=tap method=querymem-then-read areas=0x1ff50000,0x1ff70000 mode=read-only grants_added=none`.
2. **Query both areas** — `svcQueryMemory` on physical `0x1FF50000` and `0x1FF70000` (pure query, touches nothing), logging `mapped=` / `readable=` / result code per area.
3. **Denied branch** — if neither area is mapped+readable in the module's address space: one line, `DSP VERDICT tap=DENIED branch=C1-FAIL`, and the audio step ends. No retry, no mapping attempt by force, no crash path — the module continues into its normal park loop.
4. **Read set 0** (per readable area) — a data-cache invalidate over the area first (so a cacheable mapping cannot fake a "static" result; `InvalidateProcessDataCache` is already in the probe's SVC grant list and writes nothing), then `memcpy` reads only: the **frame counter** (u16 at area offset `0x7FFE`, the area's last u16) and the **output samples** (640 bytes at offset `0xA80` — Final Mix Samples, s16 stereo ×160/frame). Logged per read: `frame_counter=`, FNV-1a-64 `output_checksum=`, `output_nonzero_bytes=`, `tick_ms=`.
5. **Read set 1** — same, after a 50 ms sleep (~10 audio frames: the counter-advance test).
6. **Read set 2** — same, after a further 60 s in 1 s slices (the drift pair, and the window in which the test card has an identifiable sound playing). Exit notifications are deliberately not consumed during the wait; they stay queued for the park loop.
7. **Pool check** — `mapping_cost_bytes=0` (the identity-query route allocates nothing) plus one 64 KiB `linearAlloc`/free proving the pool still serves allocations with the areas observed (retires D3 §4.3's mapping-cost unknown for this route).
8. **Per-area summary + drift lines** — counter deltas over 50 ms and 60 s, counter rate (milli-frames/sec), parity check (area 0 counter even, area 1 odd, per 3dbrew), `samples_changed=`, `samples_nonzero=`, and the (frame counter, module tick) start/end pair (retires D3 §4.4's drift unknown as a by-product).
9. **`DSP VERDICT`** — one of the branches in §3. Then the original park loop runs as usual.

**Layout sources:** area addresses/sizes and output-samples geometry from 3dbrew *DSP Memory Region* (as cited in D3 §8 S3); in-area offsets from Azahar's HLE `shared_memory.h` (fetched this shift): Final Mix Samples at DSP word-address `0x8540` → byte offset `(0x8540−0x8000)×2 = 0xA80`, size 640 B (`ASSERT_DSP_STRUCT(FinalMixSamples, 640)`); frame counter "the very last u16 of each region" → offset `0x7FFE`. Azahar notes structure addresses "vary slightly between audio firmwares" — the probe's evidence (parity, counter cadence ~204.6 frames/s, sample liveness) is exactly what would expose a wrong-offset read as garbage/static, and the branch table in §3 reads it that way.

**Read-only guarantee:** the audio step contains no writes to the region, no `dsp::DSP` / `csnd:SND` / ndsp reference at all (binary string scan: zero hits), no `LoadComponent`, no pipe access. The only operations are `svcQueryMemory`, `svcInvalidateProcessDataCache`, `svcSleepThread`, `linearAlloc/Free` (own pool), and `memcpy` reads.

## 2. Exheader evidence (dumped from the built binary, not the RSF)

- `verify_cxi.py` on the built CXI: **PASS** (NCCH magic, content size 230×0x200 = 117,760 B = file size, exheader SHA-256 vs NCCH header, text at 0x00100000). Also PASS on the CXI as staged inside Test Package #4.
- `ctrtool` full dumps of the original probe CXI and this variant were diffed: **the only differences are the signature, the exheader/ExeFS/section hashes, and the code segment sizes** (text 0x177A0→0x17E68, ro 0x15E0→0x19E8, bss 0x6088→0x6110). Everything else is identical, including:
  - **Service access (exactly these four, in this order): `srv:`, `gsp::Gpu`, `fs:USER`, `soc:U`** — no `dsp::DSP`, no `csnd:SND`, no new grant of any kind.
  - **FS access `0x0000000000008080`** — Direct SDMC + Direct SDMC (Write Only). SDMC only.
  - Program ID `00040130000caa01` (same as the original probe — hence Package #4 *replaces* #3 on the card; they cannot coexist), product code `CTR-CAPT-PROBE`, handle table 0x40, stack 0x8000, Memory Type BASE, runnable on sleep.
- The RSF in the variant tree is **byte-identical** to the original probe's (SHA-256 `03e898a4…`, §5). No grant change was needed, so the task's stop condition was not triggered.
- Source provenance: stripping the variant's four named changes from `source/main.c` (header variant note, `BUILD_ID` value, the delimited AUDIO PROBE STEP block, its call site) leaves the original probe source **byte-identical except one blank line** at the block's insertion point. Original steps and their log lines are unchanged in behaviour.

## 3. Outcome branches the log can produce — and what each means for Phase 4 (per D3 §7)

| Log outcome | Meaning | Phase 4 consequence (D3 §7 branches) |
|---|---|---|
| `DSP VERDICT tap=DENIED branch=C1-FAIL` (no area mapped+readable) | The kernel does not expose the DSP areas to this sysmodule process. A read that *faults* instead would end the log at the last `DSP try=`/`read` TRY line with no result line — read that as the same branch, evidenced by where the log stops. | **C1 fails.** Audio is not feasible for this sysmodule shape under §0; Phase 4 closes with that verdict recorded. No escalation. |
| `tap=READABLE branch=C1-PASS-CANDIDATE` (counter advancing over 50 ms **and** 60 s, output checksum changing, nonzero samples in set 2 while identifiable sound plays) | The module can hear the live mix it does not own, read-only, with zero new grants. | **C1 passes.** Phase 4 becomes a normal design task, still gated by C2–C5 (budget funding by name, audio-sheds-first ladder, protocol revision is Nate's decision). |
| `tap=READABLE branch=C1-COUNTER-ONLY` (counter advances, samples silent or static) | Something live is mapped (the counter is the DSP's heartbeat) but the output window shows no mix — sound was not actually playing, the owner was idle, or the output offset differs in this firmware. | Inconclusive leaning negative: re-examine against the run's sound setup before any conclusion; if sound was verifiably playing, treat as D3's "samples are static/silent/garbage" branch — C1 fails in its simple form, and a `dsp::DSP`-grant variant probe would need Nate's explicit C2 decision before being built. |
| `tap=READABLE branch=C1-UNPROVEN-STATIC` (mapped+readable, counter not advancing) | What we mapped is not being written by a running DSP — no DSP owner at read time, or not the owner's instance. | Same D3 branch as above: C1 fails in its simple form; no further step without Nate's C2 decision. |
| Any of the above **plus** Nate reporting an audible glitch during the run | The tap disturbed playback. | **FAIL regardless of log** (D3 §7 step 6: ears outrank logs). Phase 4 does not proceed on a disturbing tap. |

## 4. What the card carries that the code cannot

`TEST-CARD-04.md` supplies D3 §7 step 3/6's human halves: an identifiable continuous sound playing across the probe's ~60 s window (steps 10–11 of the card), the sound-disturbed ears verdict reported alongside the log, and the instruction to send back the whole `capture.log`. Package relationship stated on the card: **#4 replaces #3** (same program ID, same `/luma/sysmodules/3dscapture.cxi` path — never co-installed).

## 5. Hashes (SHA-256)

| Artifact | SHA-256 |
|---|---|
| Variant CXI (`module-probe-audio/probe.cxi` = staged `3dscapture.cxi`, byte-identical) | `e5fb817e52055dc6a8ddd09cc5691dc86b8bdfba9606c280a40de768cb18d61b` |
| Variant source `source/main.c` | `791697dc9d2cc40c102123dfef251d198d5cac2c0b19e2fedc79307307a7cb97` |
| Variant `probe.rsf` (= original probe's RSF, byte-identical) | `03e898a4d6f2f11191fca0b7e41c345d5cfc82599717da89615de5dcbb9269d3` |
| `test-package-4/test-package-4-sd.zip` (56,085 B) | `305a0d3695822edc5e3b700240bbead5f4486b47c5cbde5b6a58353db5120f70` |
| `test-package-4/TEST-CARD-04.md` | `015106ee5da4cd014c5aa4e23b08e7e1e2388759337075a08cd5481eb04adbe6` |
| Package `config.txt` (same file as Package #3 ships) | `ed32cb3a682c7025e16b39b8618a895b8f8544760cff846749d552c4c73e8efa` |
| **Untouched originals (proof Package #3 was not modified):** `module-probe/probe.cxi` and `test-package-3/sd/luma/sysmodules/3dscapture.cxi` | `f2b9ccc64dd28fc3be477836304fd928af7fb4ebc200b760241a14ba74654d05` (both) |
| `test-package-3/test-package-3-sd.zip` | `9c5ac684c383bf02fec5b2b3a4b597d219586639f7a35c9ca7182c13c010ee4d` |

CXI size: 117,760 bytes — same as the original probe. Full ctrtool dump of the variant: `module-probe-audio/ctrtool-dump.txt`.

## 6. Package verification

`lanes/verifier/verify_package2.py` run on both `test-package-4/sd/` (dir) and `test-package-4/test-package-4-sd.zip`: **PASS, zero warnings** on both (file set matches PLACEMENT.txt exactly, REMOVAL.txt a complete mirror plus the declared `3ds-capture/capture.log` extra, all paths SD-relative under allowed roots, no denied reference in paths, text, or binary strings, sysmodule shape checks satisfied).

*End of lane record. Nothing was run on a console; no game data was used or produced.*
