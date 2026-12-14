# WCF2 PROTOCOL AMENDMENT — Half-Resolution Ladder Rungs

**Status: PROPOSAL — NOT ADOPTED.** Nothing in this document changes
`lanes/design-protocol/PROTOCOL.md` or `DESIGN.md`, and no implementer
may ship against it yet. Adoption requires: (1) Spike #2 hardware
calibration (`CALIBRATION-PREP.md` in this lane) not killing the
amended rungs (§8), (2) a coordinator/Nate decision, and (3) the actual
edits to PROTOCOL.md + a DECISIONS.md entry listed in §9. Until then
the pinned ladder (PROTOCOL §5.2, R0–R5, full-res only) is the only
conforming ladder.

**Evidence base (all QEMU instruction-counted, none hardware yet):**

- `lanes/s3-qemu/QEMU-MEASURE.md` — encode-only costs, CPI bracket
  {1.00 / 1.35 / 1.75} at 804 MHz, central content = mean(spike, photo).
- `lanes/s3-encopt/ENCOPT.md` — IFAST encoder, conversion costs (the
  A5 blind spot closed), fused BGR8 convert+downsample, full-cost
  ladder re-run, and the original §5.3 amendment sketch this document
  turns into a precise protocol proposal.
- `lanes/s3-encopt565/ENCOPT565.md` — fused RGB565 convert+downsample,
  byte-exact, and the route-by-route ladder re-run. **Its correction
  to the BGR8-only sketch is normative for this proposal:** the
  amended ladder is *not* route-independent at its top rung (§3).

**One-line summary:** insert three half-resolution rungs below R4 —
R5′ 20/5 @q70 half-res, R6′ 20/0 @q55 half-res, R7′ 10/0 @q40
half-res (new floor) — signalled entirely by the frame header's
existing `width`/`height` fields plus one newly-assigned flag bit,
produced console-side by a fused convert+downsample that costs the
same as plain conversion, and upscaled viewer-side. On the BGR8
capture route R5′ is the sustainable ceiling (24.5% of one core); on
the RGB565 route R5′ is MARGINAL (28.8%) and R6′ is the sustainable
ceiling (24.0%). 20 fps top half-res itself is sustainable on **both**
routes. Full-res service does not improve: with the IFAST encoder
the only sustainable full-res rung remains R5-class (10 fps top-only,
24.0% BGR8 / 25.6% RGB565).

---

## 1. Definitions

- **Half-res frame:** a frame captured from the full framebuffer but
  downsampled 2× in each dimension before JPEG encode. Top half-res
  is **200×120**; bottom half-res is **160×120**. No other scale
  factor is proposed. (Quarter-res — 100×60 / 80×60, top pipeline
  4.01 ms — was measured and is *priced but not proposed*:
  ENCOPT §3.3/§5.3, ~20.6 dB spike-pattern fidelity upscaled, more
  quality than a floor rung should spend when half-res already
  serves the floor with headroom. It stays on the table for Nate's
  call, out of this amendment.)
- **Scale factor** of a frame is derived, never transmitted as a
  number: `scale = native_width(screen) / width` ∈ {1, 2} in the
  amended protocol.
- Half-res applies per-frame via the rung (§3): every frame sent
  while the governor sits at R5′/R6′/R7′ is half-res for both
  screens (bottom subject to its rung fps, as today). There is no
  mixed-scale rung and no per-screen scale split in this proposal.

## 2. Console side — the fused convert+downsample

### 2.1 What it is

One pass over the stored (rotated) framebuffer that performs, per
output pixel, exactly the two-step reference computation —

1. convert each of the 2×2 source pixels to RGB888 (route-specific,
   §2.2), then
2. box-mean them with integer arithmetic (`acc / 4` per channel,
   truncating division, identical to the unfused downsampler) —

and writes half-res RGB888 scanlines directly into the existing
slice buffers. The full-res RGB888 frame is never materialised.
Output is **byte-identical** to *plain convert → separate
downsample* on every measured cell (BGR8: ENCOPT §4; RGB565: 8/8
cells byte-exact incl. host↔ARM FNV match, ENCOPT565 §2). For the
565 route the mean is taken over the **bit-replication-expanded**
RGB888 values, *not* over packed 565 fields — replication is
non-linear in the low bits, so averaging packed fields first would
be a different (wrong) function and is forbidden by this amendment.

### 2.2 Measured cost — fusion is free, the route is not

CPI-central (1.35) ms @804 MHz, top / bottom, central content:

| Converter | Insns (top) | ms top | ms bottom |
|---|---:|---:|---:|
| plain BGR8 convert (full-res) | 3,170,355 | 5.32 | 4.26 |
| **fused BGR8, factor 2** | 3,106,760 | **5.22** | **4.18** |
| plain RGB565 convert (full-res) | 4,130,387 | 6.94 | 5.55 |
| **fused RGB565, factor 2** | 4,186,687 | **7.03** | **5.63** |
| unfused 565 chain (convert + separate downsample, top, pre-encode) | — | 14.61 | — |

Fused ≈ plain convert on both routes (−2.0% BGR8, +1.4% 565 — noise).
The route gap is in conversion itself: 565 expansion costs
+1.81 ms/top-frame over BGR8 at every resolution, because every
source pixel still pays shift/mask/replicate. Fusion recovers the
entire separate downsample (unfused 565 half-res top chain incl.
encode: 19.60 ms; fused: 12.02 ms); it cannot recover the route gap.
Encode of the half-res result is route-independent to 0.05%
(ENCOPT565 §3).

### 2.3 Resulting full per-frame pipeline (fused + IFAST encode, q70)

| Route | Half-res top | Half-res bottom | Full-res top (for contrast) |
|---|---:|---:|---:|
| BGR8 | **10.21 ms** (5.22 + 4.99) | **8.16 ms** (4.18 + 3.98) | 23.98 ms |
| RGB565 | **12.02 ms** (7.03 + 4.99) | **9.60 ms** (5.63 + 3.97) | 25.59 ms |

Half-res JPEG bytes (q70, central): top 3,414 B, bottom 2,855 B
(565-derived frames: 3,442 / 2,883 B — immaterially different).
That is ~¼ the pixels and ~⅓ the bytes of full-res q70
(10,584 / 8,339 B), at 42–47% of the full-res pipeline cost.

### 2.4 Encoder companion change (bundled, separately severable)

The amended rungs are priced with **JDCT_IFAST** (ENCOPT §1/§2:
−1.61 ms/top-frame vs ISLOW, PSNR price ≤0.2 dB and 0.00 dB at
q70/q65). This amendment therefore also proposes PROTOCOL §4's DCT
row be amended for the streaming path to permit/require IFAST
(stills, if any ever exist, keep ISLOW). If the coordinator rejects
the IFAST change, the half-res rungs survive re-pricing at ISLOW
(+~8% encode: half-res top ≈ 10.6 ms BGR8) but full-res R5 falls
back to MARGINAL (25.6%, ENCOPT §5.1) — the two changes are priced
together in §3 and must not be silently unbundled in adoption.

## 3. The amended ladder (replaces PROTOCOL §5.2's table if adopted)

Governor order top→bottom. R0–R4 are **unchanged** full-res rungs.
Resolution is shed *after* R4 and *before* the final fps/quality
floor — the measured-correct shed order at the bottom of the ladder
(ENCOPT §3.4: 15 fps half-res q70 costs 15.3% *and* out-rates the
10 fps full-res option; its only price is resolution).

| Rung | Top fps | Quality | Bottom fps | Scale | CPU % of one core (BGR8 / RGB565) | MB/s (BGR8 / 565) | Verdict (BGR8 / 565) |
|---|---|---|---|---|---|---:|---|
| R0 (ceiling, aspirational) | 30 | 80 | 10 | full | 91.9 / ~94* | 0.531 | IMPOSSIBLE / IMPOSSIBLE |
| R1 | 30 | 70 | 5 | full | 81.5 / ~84* | 0.360 | IMPOSSIBLE / IMPOSSIBLE |
| R2 (start rung, unchanged) | 20 | 70 | 5 | full | 57.6 / ~61* | 0.254 | IMPOSSIBLE / IMPOSSIBLE |
| R3 | 20 | 55 | 2 | full | 51.8 / ~55* | 0.172 | IMPOSSIBLE / IMPOSSIBLE |
| R4 | 15 | 55 | 0 (off) | full | 36.0 / 38.4 | 0.120 | MARGINAL / MARGINAL |
| **R5′** | **20** | **70** | **5** | **half** | **24.5 / 28.8** | 0.083 / 0.084 | **SUSTAINABLE / MARGINAL** |
| **R6′** | **20** | **55** | **0 (off)** | **half** | **20.4 / 24.0** | 0.069 / 0.069 | **SUSTAINABLE / SUSTAINABLE** |
| **R7′ (new floor)** | **10** | **40** | **0 (off)** | **half** | **10.2 / 12.0** | 0.034 / 0.035 | **SUSTAINABLE / SUSTAINABLE** |

\* 565-route R0–R3 were not separately tabulated in ENCOPT565 (only
"R4 worse, verdict unchanged" + the §4 per-frame deltas); the ~values
are the BGR8 figure plus the measured +1.62/+1.29 ms per-frame route
delta at the rung's rates. Verdicts are ENCOPT565's own.

Reference point, **not** a governor rung in this proposal: full-res
R5 (10/0 @q40) at 24.0% (BGR8, SUSTAINABLE) / 25.6% (565, MARGINAL).
Adoption decision needed (§9, Q1): either (a) the amended sequence
replaces R5 with R5′–R7′ exactly as ENCOPT §5.3 proposed, or
(b) R5-full is retained between R4 and R5′ as an extra rung for
viewers/users who prefer resolution over rate. This proposal
recommends (a) — one floor sequence, no rung whose only virtue is
being the old floor — but flags it as Nate's call, not a measurement.

**CPI sensitivity (the bracket, stated per amended rung):**

| Rung | CPI 1.00 (BGR8 / 565) | CPI 1.35 central | CPI 1.75 (BGR8 / 565) |
|---|---:|---:|---:|
| R5′ | 18.1% / 21.4% | 24.5% / 28.8% | 31.8% / 37.4% |
| R6′ | ~15.1% / ~17.8% | 20.4% / 24.0% | ~26.4% / 31.1% |
| R7′ | ~7.6% / ~8.9% | 10.2% / 12.0% | 13.2% / 15.6% |

(CPI-1.00/1.75 cells not printed by the source lanes are the central
figure scaled by 1.00/1.35 and 1.75/1.35 — exact, since every cost in
the model is insns × CPI.) Reading: the amendment does not change
CPI fragility. At the pessimistic edge *no* rung except R7′ is
sustainable on either route; the governor's existing fast step-down
(§5.3) is what makes that survivable — it settles at R6′/R7′ instead
of oscillating at a rung it cannot hold. Thresholds unchanged:
SUSTAINABLE = CPU ≤25% of one core **and** ≤1.0 MB/s; MARGINAL =
≤50% CPU and ≤2.5 MB/s. Wi-Fi binds at no amended rung (worst
0.084 MB/s).

**Config caps (§5.2/§7 interaction):** caps filter the amended table
exactly as the pinned one — a rung is ineligible if its fps/quality
exceeds config. Scale is not a config axis in this proposal; a
config that wants full-res only achieves it by capping fps ≤15
(making R5′/R6′ unreachable only if Q1(b) is adopted — under Q1(a)
there is no full-res rung below R4, which is a real product
consequence of (a) and a second reason Q1 is Nate's call).

## 4. Wire signalling — how a frame says "I am half-res"

**No format change.** The 32-byte header stays 32 bytes, version
stays 2, `header_len` stays 32. Three existing fields already carry
the information; this amendment assigns one reserved flag bit as a
redundant check and widens the validation table:

1. **`width` / `height` (offsets 16/18) carry the scale.** Amended
   legal (screen, width, height) triples:
   `(0, 400, 240)` full top · `(0, 200, 120)` half top ·
   `(1, 320, 240)` full bottom · `(1, 160, 120)` half bottom.
   No other pair is ever sent. A receiver derives scale from these
   fields alone and needs no new state.
2. **`flags` bit 3 (offset 7) is assigned `RES_HALF`** (bits 3–7 are
   reserved in pinned WCF2; bit 3 is currently "send 0"). Amended
   rule: bit 3 MUST be set iff the frame is half-res per (1), MUST
   be 0 on full-res frames. A receiver MUST treat a mismatch between
   bit 3 and the width/height pair as a §2.6 rules 1–6 failure
   (desync → close + rediscover). Rationale: the bit buys nothing
   the dimensions don't already say — deliberately. It makes scale
   visible to header-only tooling (log parsers, the Witness stats
   path before decode) and turns a whole class of encoder scale
   bugs into an immediate, diagnosable desync instead of a silently
   mis-scaled picture.
3. **`CONFIG_CHANGED` (bit 1) semantics widen by consequence:** its
   pinned trigger set is {dimensions, quality rung, screen enable
   set}; a scale change *is* a dimensions change, so the first frame
   at R5′ after R4 (and the first half→full frame stepping back up)
   already carries CONFIG_CHANGED under pinned text. No wording
   change needed; §9 lists a clarifying sentence only.
4. **Unchanged fields:** `quality` (ladder qualities only; R5′=70,
   R6′=55, R7′=40 are already ladder values), `colour_format` (0),
   `slice_index` (0), `payload_len` (half-res payloads ~3.4 KB are
   far inside the 160 KiB ceiling; the ceiling does not move),
   `frame_counter` semantics (a half-res capture consumes a counter
   value exactly as a full-res one — §2.5 is scale-blind already),
   CRC (§2.7, over the half-res JPEG as sent).

**Old-viewer behaviour (stated, not hidden):** a pinned-WCF2 viewer
receiving a half-res frame fails amended-rule (2)'s predecessor —
pinned §2.6 rule 4 requires width/height to match *the* pinned pair
per screen, so it closes the connection and re-enters discovery.
That is a clean, diagnosable failure (repeated connect/desync loop
while the console sits at a half-res rung), not corruption — but it
means **the amendment is not deployable console-only**: console and
viewer must ship together, and the governor MUST NOT enter a
half-res rung for a viewer that has not been updated. Since WCF2
has no handshake (§1.3), there is no capability negotiation to gate
on; in practice both sides are this project's own builds and ship
as a pair. This is the amendment's sharpest edge and is named here
so adoption is eyes-open.

## 5. Slice geometry under half-res (amends §3.1–§3.2)

- Slice definition is unchanged in kind: 32 consecutive *output*
  lines per slice, upright, top line first. A 120-line half-res
  frame has **4 slices** (32, 32, 32, 24). `slice_count` (offset 13)
  therefore takes the value **4** for half-res frames and remains
  **8** for full-res frames; it stays informational (receivers MUST
  NOT frame by it).
- MCU note: 120 lines is not a multiple of the 16-line 4:2:0 MCU
  row (120 = 7×16 + 8). The final slice (24 lines = 1.5 MCU rows)
  breaks pinned §3.1's "never splits an MCU across a yield point"
  property for the last boundary only. This is an *encoder-internal*
  matter — libjpeg pads the final MCU row internally and the emitted
  JPEG is a conformant 200×120 / 160×120 baseline stream — but the
  pinned text claims the property absolutely, so adoption must
  amend §3.1 to scope the property to full-res frames and state the
  half-res exception. Widths (200, 160) and height 120 are all
  multiples of 8, so 4:2:0 chroma geometry needs no edge blocks
  beyond the standard final-row padding. (Widths 200/160 are *not*
  multiples of 16 either — same internal-padding situation on the
  right edge; decoded dimensions are exactly as signalled.)
- Buffers (§3.2/§3.3): **no allocation changes.** The fused
  converter writes into the existing ping-pong slice buffers (a
  half-res slice needs 200×32×3 = 19,200 B of the 38,400 B buffer);
  staging, send ring, and the 596,992 B total are untouched. The
  §3.3 rule "no allocation whose size depends on a ladder rung"
  survives the amendment verbatim — scale changes pacing, quality,
  and the fused converter's output dimensions only.
- Abort deadline (§3.4): the 2×-top-interval rule keys off the
  current rung's top interval, which is well-defined for R5′–R7′
  (100 ms at 20 fps, 200 ms at 10 fps). No change beyond §3.1's
  slice-count wording.
- Yielding (§3.5): unchanged; a half-res frame yields 3 times
  between its 4 slices instead of 7 — strictly less uninterruptible
  work per frame than any full-res frame.

## 6. JPEG parameters (§4) under the amendment

Baseline DCT sequential, YCbCr 4:2:0, standard Huffman (optimise
OFF — measured +2.59 ms/top-frame for bytes Wi-Fi never needs,
ENCOPT §6.2), restart_interval 0, JFIF APP0 only: all unchanged.
The one §4 change is the §2.4 companion above: DCT method for the
streaming path becomes JDCT_IFAST. Payloads remain one complete
self-contained JPEG per frame (§2.1 untouched) — any standard
decoder decodes a half-res payload standalone, and the viewer's
framing logic (`header_len + payload_len`) is scale-blind.

## 7. Viewer side — upscale and display

Applies to both viewers: the standalone `pc_viewer.py` (Pillow) and
the Witness app's Capture tab (`app/wcapture.py`, stdlib pure-Python
decoder, v4.1).

1. **Decode at native (half) size, upscale for display only.** The
   decoded image is 200×120 / 160×120; display upscales it to the
   screen's display size (400×240 / 320×240) with **bilinear**
   interpolation — the exact behaviour ENCOPT §3.3 priced its PSNR
   against (Pillow `BILINEAR`). Nearest-neighbour is forbidden for
   display (it would misrepresent the stream's fidelity); no
   sharpening or other post-processing (pinned §4's "no
   post-processing" viewer rule is amended to permit *this one*
   named operation, display-resize only, never stored or re-encoded).
2. **Honest resolution in the UI.** Whenever the latest frame for a
   screen is half-res, the viewer MUST label it as such (e.g.
   `top 200×120 ↑400×240 · R5′`), alongside the existing rung/stats
   line. A viewer that silently upscales is non-conforming under
   the amendment — the user must always be able to tell resolution
   was shed. (ENCOPT §5.3 named this obligation; this section pins
   it.)
3. **Fidelity the user is accepting (priced, ENCOPT §3.3):**
   half-res q70 upscaled vs the full-res stream's own fidelity:
   25.50 dB PSNR (edge-heavy spike pattern) / 32.19 dB (photo);
   vs original: 22.94 / 30.20 dB. Text and hard edges are what
   half-res spends; smooth content barely notices. This is the
   whole price, and §7.2 exists so it is paid visibly.
4. **Decode cost falls, display rate rises (Witness tab).** The
   Capture tab's pure-Python decoder is the viewer's bottleneck
   (~149 ms flat / ~393 ms photo at full-res 400×240, TAB.md).
   A half-res frame has ¼ the pixels/MCUs, so decode cost drops
   roughly fourfold (estimate from pixel count, *not* measured on
   the tab — flagged as the one unmeasured number in this section);
   the tab's drop-if-busy display shed therefore engages far less
   at R5′–R7′. The standalone Pillow viewer is not decode-bound at
   any rung and changes only per §7.1/§7.2.
5. **Validation changes (viewer):** §2.6 rule 4's pinned-pair check
   becomes the §4(1) four-triple check plus the §4(2) flag/dimension
   consistency check. CRC-failure and decode-failure handling are
   unchanged. Counter-gap drop accounting is unchanged (scale-blind).
6. **Discovery (§6) and config (§7 of PROTOCOL):** untouched. A
   half-res rung is discoverable, connectable, and persistent
   last-known exactly as any other rung; there is nothing new to
   discover.

## 8. What Spike #2 hardware evidence confirms or kills

Spike #2 (`spike2-full`, Test Package #2) is a **fixed full-res R2**
run (top 20 / bottom 5, q70, 4:2:0, ISLOW-class encoder, BGR8 route,
conversion included in `enc_ms`). It never sends a half-res frame —
so it cannot confirm the amended rungs *directly*. What it does is
**calibrate the one free parameter every amended number is derived
from**: the real pipeline cost vs the QEMU instruction-count model
(equivalently, the effective CPI / pipeline factor — see
`CALIBRATION-PREP.md`). Predictions it is tested against (CPI-central
1.35, BGR8, ISLOW + plain convert — the spike's own configuration):

| Quantity (Spike #2 log) | QEMU-model prediction | Confirms if | Kills / demotes if |
|---|---|---|---|
| Median top `enc_ms` (FRAME lines; `enc_ticks` preferred) | 25.58 ms (range across CPI bracket: 18.95–32.97 ms) | ≤ 25.6 ms ⇒ implied CPI ≤ 1.35 ⇒ §3 table stands as written | > 32.97 ms ⇒ implied CPI > 1.75, outside the bracket ⇒ **all** amended verdicts void, re-price before any adoption |
| Median bottom `enc_ms` | 20.51 ms (15.19–26.50 ms) | bracket overlaps top's (A4 holds on hardware) | non-overlap ⇒ per-screen factors; half-res bottom costs re-derived before R5′ (the only amended rung with a bottom stream) is adopted |
| Achieved fps (TICK `fps_sent_*`, CLEAN EXIT totals) | R2 load = 61.4% of a core ⇒ spike should *hold* 20/5 with drops ≈ 0 despite R2 being IMPOSSIBLE *as a ≤25%-budget rung* (the spike has no governor and may spend the core) | holds 20/5, drops ≈ 0 ⇒ pipeline behaves as modelled at R2's shape | cannot hold 20/5 ⇒ per-second encode load > 1000 ms ⇒ factor far above model ⇒ amended ladder dead as priced |
| Mean top `enc_bytes` | spike-pattern world: 7,242 B (spike scene) – 11,245 B (six-scene mean) at q70 | inside ⇒ byte column (§3 MB/s) stands | ≫ 11,245 B ⇒ size axis re-anchored; MB/s verdicts re-checked (huge headroom — 0.084 vs 1.0 MB/s — makes this a kill only in an extreme case) |
| Implied CPI ∈ [1.00, 1.35] | — | R5′ sustainable on **both** routes (565: 21.4%); R5-full also sustainable on 565 (19.0%) | — |
| Implied CPI ∈ (1.35, ~1.59] | — | BGR8 table stands; on 565, R5′ stays MARGINAL, R6′ sustainable until CPI ≈ 1.41, marginal above | R6′-565 sustainability is the first casualty — if the route verdict is 565 *and* CPI lands here, the 565 sustainable ceiling drops to R7′ for practical purposes |
| Implied CPI ∈ (1.59, 1.75] | — | R7′ sustainable on both routes (≤15.6%); amendment still worth adopting for R7′ + BGR8 R6′ (~26% marginal) | R5′ dead on both routes as a *sustainable* rung; adoption shrinks to "R6′/R7′ only" |

Per-rung kill lines (CPI-central re-priced at the measured CPI,
`calibrate.py` in this lane computes exactly this): a rung is
**killed** if its calibrated CPU > 50% (beyond MARGINAL), **demoted**
if it crosses 25%. On the model's numbers the fragility order is
R5′-565 first, then R5′, then R6′, with R7′ robust across the whole
bracket on both routes. One more evidence limit, stated plainly:
Spike #2 prices the *full-res* pipeline; transferring its calibration
to half-res rungs assumes the fused converter + scaled encode scale
by the same factor as the full-res pipeline (same code shapes, same
memory system — reasonable, and the only assumption available until
a half-res spike variant runs). A half-res hardware spike is the
follow-up that removes this assumption; it is **not** a precondition
this proposal hides — adoption on Spike #2 evidence alone adopts
that transfer assumption knowingly.

## 9. Exact PROTOCOL.md sections adoption would change

| PROTOCOL.md section | Change |
|---|---|
| §2.3 header table | `screen_id` row: note scale is carried by width/height; `flags` row: pointer to new bit 3; `slice_count` row: "8 full-res / 4 half-res"; `width`/`height` rows: the four legal triples of §4(1) above |
| §2.4 flags table | New row: bit 3 `RES_HALF` with the §4(2) MUSTs; reserved range becomes bits 4–7; clarifying sentence that CONFIG_CHANGED already covers scale changes |
| §2.6 rule 4 (+ rule list) | Pinned-pair check → four-triple check + RES_HALF/dimension consistency as a rules 1–6 (desync) failure |
| §2.8 worked example | Unchanged (full-res example stays valid); optionally add a half-res example |
| §3.1 slice definition | Slice-count for 120-line frames (4 slices, last 24 lines); MCU-split property scoped to full-res with the half-res exception stated (§5 above) |
| §3.2 slice buffers | One sentence: half-res slices use a prefix of the same buffers; no new allocation |
| §4 JPEG table | DCT method row: streaming path JDCT_IFAST (stills ISLOW); viewer-decoding paragraph: the §7.1 bilinear display-upscale carve-out + §7.2 honest-resolution label obligation |
| §5.2 ladder table | Replaced by §3's table (subject to Q1); shed-order paragraph gains "then resolution (R4→R5′)"; config-cap paragraph gains the §3 config note |
| §5.3 governor | No rule changes; one sentence noting `cpu_frac` at half-res rungs is measured on the fused pipeline as elsewhere |
| §5.5 session start | Unchanged (start rung remains R2 full-res) |
| §8 logging | Console log gains per-frame scale (or rung) so a hardware log can be read against §8's table; viewer stats gain the §7.2 resolution label |
| §9 conformance | Console + viewer checklists gain the half-res items (§§4–7 above) |
| DECISIONS.md | New entry recording: half-res adopted, shed position, RES_HALF bit assignment, Q1 outcome, IFAST bundling, quarter-res rejected-for-now with its price |

**Open questions for the adoption decision (not for implementers):**
Q1 — R5-full: replaced (recommended) or retained as an extra rung?
Q2 — Capture route: if probe2's verdict has not landed when adoption
is considered, adopt route-conditionally (table as written) or wait?
Q3 — Quarter-res: confirm parked, or does Nate want it as a rung
below R7′ at its measured price?

## 10. Provenance

All numbers are copied from the three Shift-3 measurement lanes
cited in the header; no new measurement was made for this proposal
and no number here is a hardware number. Where a cell was derived
rather than printed by a source lane (565 R0–R3 estimates, CPI
corner cells for R6′/R7′, Witness half-res decode estimate), the
text says so at the cell. DESIGN.md and PROTOCOL.md were read, not
edited.

---

## Implementation status — 2026-12-12 (Lane S5-LADDER-MODULE)

**Status unchanged: PROPOSAL — NOT ADOPTED.** This note records
implementation only; it adopts nothing. Both Q1 variants are now
implemented in the streaming module **behind a config switch**
(`ladder_variant = pinned | halfres_a | halfres_b`, default
`pinned` = the adopted PROTOCOL §5.2 ladder, behaviour proven
byte-for-byte by the unchanged Shift-2 governor host suite):

- `halfres_a` = Q1(a): R0–R4 + R5′/R6′/R7′ (§3 table as written).
- `halfres_b` = Q1(b): R0–R4 + R5-full retained + R5′/R6′/R7′.

Wire signalling is implemented exactly per §4 (width/height carry
the scale, flags bit 3 `RES_HALF`, `slice_count` 4, CRC/counters
unchanged) in the module's synthetic capture path, with the §2
fused convert+downsample host-proven byte-identical to the
two-step reference. 213 host checks, all PASS; rebuilt CXI has
zero exheader delta vs the AUDIT-5 build. The rebuilt CXI is a
tree artifact awaiting Nate's Q1 ruling — **Test Package #6 was
not re-staged**, and no viewer-side (§7) work was done in that
lane. Full record: `lanes/s5-ladder-module/LADDER-MODULE.md`.
Adoption still requires the §9 edits to PROTOCOL.md + a
DECISIONS.md entry, which remain Nate's/coordinator's to make.
