# WCF2 PROTOCOL AMENDMENT — JPEG COM-Segment Console Timestamps

**Status: PROPOSAL — NOT ADOPTED.** Nothing in this document changes
`lanes/design-protocol/PROTOCOL.md` or `DECISIONS.md`, and no
implementer may ship against it yet. Adoption requires a
coordinator/Nate decision and the actual edits to PROTOCOL.md + a
DECISIONS.md entry listed in §9. Until then the pinned spec —
including §4's "no embedded comments" line, which this amendment
would carve out — is the only conforming spec. This mirrors the
half-res amendment's posture (`lanes/s4-polish/PROTOCOL-AMENDMENT-HALFRES.md`).

**Why this exists:** Shift 6's latency model
(`lanes/s6-latency/LATENCY-MODEL.md`) leaves its row 9 — **console
send-queue dwell** — AWAITS-HARDWARE with no absolute value
obtainable from the pinned protocol, because WCF2 carries exactly
one console timestamp (`capture_tick_ms`, header offset 24) and the
console and PC clocks share no origin. The model's §5 names the
only fix: "the JPEG COM-segment spec amendment sketched in
`lanes/s2-latency/LATENCY.md` §3 — a coordinator/Nate decision, not
yet taken." This document turns that sketch into a precise,
adoptable proposal, and refines it in one place: the sketch's three
ticks become **four** (§3), because the fourth is the only one that
separates queue dwell from network transit.

**One-line summary:** the encoder embeds one 32-byte COM segment
(`FF FE`, magic `WCFX`) in every frame's JPEG carrying four console
ticks — capture, encode-done, enqueue, send-start — from the same
monotonic ms clock as the header's `capture_tick_ms`. Framing,
header, CRC rules, discovery, and the ladder are untouched; old
viewers display new frames unchanged (every standard JPEG decoder
skips COM), new viewers treat a missing or invalid COM as "no data",
never as an error. Cost: **36 bytes per frame** on the wire and one
in-ring patch by the send thread (§4). On the first hardware stream
this closes latency-model row 9 **absolutely**, converts the
console-pipeline rows from EMULATED to per-frame MEASURED, and makes
row 11's transit distribution exact above its floor (§7) — it does
not, and cannot, close sampling wait, the framebuffer-access split,
or glass-to-glass (§7.2).

---

## 1. The segment — exact layout

Exactly **one** WCFX COM segment per frame, emitted before the SOS
marker. Its position relative to other header-region markers (APP0)
is **not** pinned: parsers MUST scan all pre-SOS segments (§6).
Console-side it is written during encode (libjpeg
`jpeg_write_marker(..., JPEG_COM, ...)` after
`jpeg_start_compress`), i.e. it is part of the payload before the
header is built at enqueue time (PROTOCOL §2.2) — with one field
left as a sentinel and patched later (§4).

JPEG segment framing (ISO 10918, not WCF2, rules): marker `FF FE`,
then a **big-endian** u16 length that counts its own 2 bytes. This
length field is the **only big-endian value in the amendment**; it
belongs to the JPEG container. Every field inside the data block is
**little-endian**, per PROTOCOL.md's conventions preamble.

| Offset in data block | Size | Field | Rule |
|---|---|---|---|
| 0 | 4 | `magic` | ASCII `"WCFX"` = `57 43 46 58` |
| 4 | 1 | `com_version` | u8 = **1**. A parser that does not know the version treats the COM as absent (§6) — forward tolerance without a negotiation. |
| 5 | 1 | `screen_id` | u8, 0/1. Duplicates the header field as a cross-check and so a saved `.jpg` is self-describing. |
| 6 | 2 | reserved | u16, send 0, ignore on receipt. |
| 8 | 4 | `frame_counter` | u32 LE. Duplicates header offset 8 (cross-check; payload-only forensics). |
| 12 | 4 | `capture_tick_ms` | u32 LE. **Must equal** header offset 24 for the same packet (cross-check). |
| 16 | 4 | `encode_done_tick_ms` | u32 LE. Tick at the moment the frame's encode finished into the staging buffer (the §2.2/§3.3 "successful finish" instant). |
| 20 | 4 | `enqueue_tick_ms` | u32 LE. Tick at the moment the complete packet (header + payload) was atomically enqueued to the send ring (§3.3), or — for a frame dropped at the queue — never exists, because a dropped frame has no payload. COM exists only on sent frames. |
| 24 | 4 | `send_start_tick_ms` | u32 LE. Tick sampled by the send thread **immediately before the first `send()` call for this packet's first byte**. Written by the in-ring patch (§4); the value in the payload at enqueue time is the sentinel `0`. |
| 28 | 4 | `com_crc32` | u32 LE. zlib CRC-32 (PROTOCOL §2.7 parameters) over data-block bytes 0–27. |

Data block: **32 bytes**. Segment on the wire: 2 (marker) + 2
(length = 34) + 32 = **36 bytes per frame**. At R0's full rate
(30 top + 10 bottom fps) that is 1,440 B/s against a 0.531 MB/s
stream — 0.27%. `payload_len` grows by 36; the 160 KiB
`MAX_PAYLOAD` ceiling and the §3.3 memory table do not move (the
COM lives inside the existing staging buffer; no allocation
changes, and the §3.3 rule "no allocation whose size depends on a
ladder rung" survives verbatim). `STREAM_END` packets
(`payload_len == 0`) carry no COM, trivially.

**Why an inner CRC when the header's `payload_crc32` already covers
the payload?** For the payload-only path: a JPEG saved by the
viewer (a Witness screenshot) has no WCF2 header, and the inner CRC
+ magic + counter are what make the segment trustworthy standalone.
It also bounds the blast radius of a coincidental `WCFX` byte
sequence in a foreign COM segment (a foreign encoder's comment
starting with those 4 bytes would still need a valid CRC and
plausible tick ordering to be believed — §6). Cost: 4 bytes.

**Why no header flag bit signals "COM present"?** Considered and
rejected. `flags` bits 4–7 remain reserved (bit 3 is spoken for by
the half-res proposal's `RES_HALF`). A bit would buy header-only
tooling a shortcut, but detection by marker scan is cheap (the
viewer decodes every frame anyway; the scan stops at SOS), and a
bit creates a new consistency-failure question — bit set but COM
absent/corrupt — that the scan-only design simply does not have:
the COM is there and valid, or it is as if it were never sent.
(If Nate wants the bit for log tooling anyway, assigning bit 4
`EXT_TICKS` with a "receivers MUST NOT validate against it" rule is
a one-line addition at adoption; this proposal's recommendation is
no bit. Recorded as open question Q2, §10.)

## 2. Clock source, resolution, wraparound

- **One clock.** All four ticks, and the header's `capture_tick_ms`,
  come from the **same** console monotonic millisecond clock the
  pinned spec already assumes (§2.3: "console monotonic millisecond
  tick"). Differences between ticks of the same frame are therefore
  exact durations on one clock — no sync, no offset, no estimation.
  Wall-clock time is never used (PROTOCOL conventions).
- **Resolution is 1 ms, and that is a stated limit, not a hidden
  one.** At a healthy rung the ring dwell of many frames will read
  **0 ms** — the queue was empty when the frame arrived, and the
  amendment honestly reports "sub-millisecond" as 0. The terms this
  amendment closes (§7) are closed to ±1 ms quantisation per
  segment boundary. Microsecond ticks were rejected: they would
  need a second clock unit on the wire, break the "same clock as
  the header field" cross-check, and measure a queue whose policy
  timescale (§5.4's 250 ms send timeout, 500 ms governor tick) is
  milliseconds.
- **Wraparound.** u32 ms wraps at 2³² ms ≈ 49.7 days, exactly as
  the pinned header field does. All segment durations are computed
  by **wrapping subtraction** (PROTOCOL §2.3/§2.5 rule), and a
  duration is valid iff the wrapped result is < 2³¹. Within one
  frame the four ticks are monotonic —
  capture ≤ encode-done ≤ enqueue ≤ send-start under wrapping
  subtraction — and every consecutive step is physically bounded
  by the §3.4 frame deadline (≤ 200 ms) plus the §5.4 send path;
  a step that fails the wrap rule marks the COM invalid (§6), it
  never marks the frame invalid. A session would have to run
  49.7 days *and* straddle the wrap mid-frame for a legitimate
  COM to be rejected, and even then the cost is one frame's
  diagnostics, not the frame.

## 3. The field set — why these four ticks, and what was rejected

The chain the latency model prices is:

```
capture ──► encode ──► staging/header ──► send ring ──► send() ──► wire
   │            │             │                │             │
capture    encode_done     enqueue        send_start    (arrival, PC clock)
```

| Tick | Segment it closes | Justification |
|---|---|---|
| `capture_tick_ms` | — (anchor) | Already in the header; duplicated so the COM is self-contained and cross-checkable. A COM whose capture tick disagrees with its own packet's header is an encoder bug made visible, not a stream fault (§6). |
| `encode_done_tick_ms` | **encode duration** = encode-done − capture | The first frame-wide instant after capture that exists (see rejected ticks below). Splits "console was working on the frame" from "frame was waiting" — the split the entire amendment exists for. |
| `enqueue_tick_ms` | **staging dwell** = enqueue − encode-done | Expected ≈ 0 (header build + ring copy). That is the point: it isolates the enqueue-or-drop boundary (§3.3/§5.4), so ring dwell is measured clean, and a non-zero staging dwell on hardware would be a finding, not noise smeared into queue dwell. This is the sketch's third tick, kept. |
| `send_start_tick_ms` | **queue dwell** = send-start − enqueue; and **console residence** = send-start − capture | **The refinement over the S2 sketch.** With only the sketch's three ticks, the viewer knows when a frame entered the ring but not when it left: arrival − enqueue lumps ring dwell together with kernel/socket dwell, serialisation, and propagation — rows 9 and 11 of the latency model stay fused. Send-start is the last instant the console can timestamp; everything after it is network by definition. It costs the §4 patch mechanism, and §4 shows that mechanism is small, single-owner, and fail-safe. It is **separately severable** (Q1, §10): dropping it degrades the amendment to the sketch — encode and staging still close absolutely; rows 9+11 remain one lump, relatively measurable only. |

**Rejected candidate ticks:**

- **Framebuffer-access-done / convert-done.** There is no such
  frame-wide instant: the §3.2 pipeline interleaves capture →
  convert → encode *per slice*, so "access finished" is true eight
  times per frame, never once. A tick would be a fiction. (This is
  also why §7 is precise that row 2 is not separately closed.)
- **Send-done** (after the last `send()` returns). Kernel acceptance
  is not wire departure; it would need a second patch pass or a
  trailer, and send-start + `payload_len` + arrival already bound
  the interval it would describe.
- **A display/vblank tick** (when the frame's content appeared on
  the console screen). The sysmodule does not own that instant and
  cannot timestamp photons; sampling wait stays a rung-rate
  statistic (latency-model row 1) regardless of this amendment.

**What is deliberately not in the segment:** no rung/quality
(the header already carries quality; rung is console log state), no
ring-occupancy snapshot (the governor already logs `backlog` per
§5.3/§8; per-frame occupancy is a possible v2 field if hardware
shows it is needed — the reserved u16 and `com_version` are the
extension path), no PC-side fields (the channel is one-way, §1.3,
and stays so).

## 4. The send-start problem, and the in-ring patch

`send_start_tick_ms` does not exist when the payload is finalised:
the header — including `payload_crc32` over the payload — is built
at enqueue (§2.2), and the send thread may not touch the packet
until milliseconds later. Pretending otherwise (e.g. stamping
enqueue time into a field *named* send-start) would falsify the one
number the amendment exists to provide. The honest mechanism:

1. At encode time the field is written as the sentinel **0**, the
   inner CRC is computed over the block as-is, and the packet is
   enqueued exactly as today. The console **records the byte offset
   of the COM data block within the packet** alongside the ring
   entry (ring bookkeeping, not wire data — the offset is
   encoder-determined and constant for a given encoder build).
2. The send thread, owning the packet and **before its first
   `send()` of that packet**, patches in place, in this order:
   (a) `send_start_tick_ms` := current tick; (b) recompute
   `com_crc32` over data bytes 0–27 and write it; (c) recompute
   `payload_crc32` over the payload and write it into the header
   (offset 28). Then it sends as today.
3. Cost: one CRC-32 over ≤ 160 KiB (typical frame ~40 KB: tens of
   microseconds on the ARM11 with a table CRC; the 160 KiB worst
   case is sub-millisecond) plus 32 bytes for the inner CRC, once
   per frame, on the send thread — which is otherwise I/O-bound.
   No new allocation, no new thread, no change to the §5.4 rule
   that a stalled viewer kills its connection: the patch happens
   before the first send, inside the existing 250 ms timeout
   budget's noise floor.
4. **Fail-safe:** if a bug ever ships a packet unpatched, the
   sentinel 0 fails the §6 ordering check (send-start "before"
   capture by ~the whole session uptime) and the viewer treats that
   frame's COM as absent. The picture is never affected. The
   prototype demonstrates exactly this case (§8, check 9).

An alternative — defining the fourth tick at *dequeue* time by the
encoder thread — was rejected: dequeue *is* enqueue's other side in
this design only when the ring is empty; under load they differ by
exactly the dwell being measured.

## 5. Console-side obligations (if adopted)

- Emit exactly one WCFX COM per non-`STREAM_END` frame, per §1,
  from the same clock as the header tick.
- Record the COM offset at enqueue; patch per §4 before first send.
- Nothing else changes: ladder, governor signals, pacing, abort
  rules, send timeout, discovery, config — all untouched. The
  governor does not consume COM data (it already has its own
  `backlog`/`queue_drops` signals, §5.3); the COM is a *diagnostic
  export*, not a control input. That separation is deliberate: a
  measurement channel that feeds the controller it measures would
  contaminate both.

## 6. Viewer-side parsing (if adopted)

1. Scan markers from SOI until SOS or EOI, honouring segment
   lengths (never byte-searching entropy data). The **first**
   segment with marker `FF FE` whose data begins `WCFX` is the
   candidate; any other COM segment (foreign comment) is skipped
   and scanning continues. Absence of a candidate ⇒ COM absent.
2. Validate the candidate, in order: data length ≥ 32;
   `com_version` known (else absent); inner CRC matches; tick
   ordering per §2; cross-checks — `screen_id`, `frame_counter`,
   `capture_tick_ms` equal the packet header's. **Any failure ⇒
   treat as absent.** Increment a `com_invalid` diagnostic counter
   (viewer §8 stats), display the frame normally.
3. **A COM problem is never a §2.6 event.** Rules 1–7 are untouched;
   the payload CRC has already vouched for the bytes before COM
   parsing runs. COM handling mirrors §2.6's decode-failure
   philosophy: discard the *diagnostics*, keep the frame, continue.
4. Derived per-frame values (all exact on the console clock):
   `encode_ms`, `staging_ms`, `queue_dwell_ms`,
   `console_residence_ms`. Viewer §8 stats gain medians/p95 for
   these plus the §7.1 transit estimate, each labelled with whether
   COM was present — a viewer must never present a COM-less stream's
   missing dwell as 0.

## 7. What this closes in the latency model — and what it cannot

Reference: `lanes/s6-latency/LATENCY-MODEL.md` §2 rows, §5 gap table.

### 7.1 Closed on the first hardware stream

| Model term | After adoption | Precisely |
|---|---|---|
| **Row 9 — send-queue dwell (absolute)** | **CLOSED** | Per frame, exact to 1 ms quantisation: ring dwell = send-start − enqueue; the row's own definition (encode-done → bytes sent) = staging + ring dwell, both reported. No estimator, no window, no rig. This is the term the model says is obtainable "absolutely, only if the COM-segment amendment is adopted" — this is that amendment. |
| **Rows 3–8 — console convert+encode (EMULATED → MEASURED)** | **CLOSED as a sum** | capture → encode-done is measured per frame, in-band, under real governor load — superseding the QEMU instruction-count × assumed-CPI model for the *sum* of framebuffer access + convert + encode, and giving the Spike #2 CPI calibration a per-frame hardware counterpart on every stream, not one log. It does **not** split the sum's components (§7.2). |
| **Row 11 — network transit (was: relative only)** | **CLOSED as a distribution; absolute floor by estimator** | Per frame, arrival − send-start = transit + (unknown constant clock offset). The min-filter estimator (windowed minimum of arrival − send-start; prototype §8) cancels the offset up to how close the window's best frame came to the path's true minimum transit: the **shape** of the transit distribution (median/p95/spikes above the floor) is exact, and the absolute floor carries a bounded, stated estimator error — not a per-frame absolute. Serialisation (row 10) remains inside transit; splitting it still needs the assumed link rate, as today. |
| **Row 19 support — reconciliation** | **Improved** | With console residence exact, the §5/LATENCY.md §4 rig reconciliation (rig total vs model sum; investigate gaps > 10 ms) loses its largest unknown on the console side. |

### 7.2 Not closed — stated so adoption is eyes-open

| Model term | Why not |
|---|---|
| Row 1 — sampling wait | A photon's arrival between capture ticks is not a timestampable event for the sysmodule. Stays a rung-rate statistic (interval/2 mean), exactly as the model has it. |
| Row 2 — framebuffer access, separately | No frame-wide "access done" instant exists in the sliced pipeline (§3). It is inside the now-measured capture → encode-done sum, inseparable from convert+encode without per-slice instrumentation this amendment does not propose. |
| Row 10 vs 11 split — serialisation vs propagation | Both live after send-start. Byte counts + an assumed link rate estimate serialisation today; the amendment adds no new leverage. |
| Rows 18/19 — Tk/compositor/panel, glass-to-glass | PC-display-side and photon-side terms. Still rig-only (camera/photodiode), unchanged. The amendment shrinks what the rig must explain; it does not replace the rig. |
| Per-frame *absolute* one-way latency | Impossible without a shared clock, and WCF2's one-way channel (§1.3) forbids a sync exchange — unchanged by design. What the viewer can show is console residence (exact) + transit above an estimated floor (labelled estimate). Any UI that summed them into an unlabelled "latency" would be inventing the offset, and §6.4 forbids presenting it that way. |

## 8. Prototype — PC-side embed/parse pair (built and run)

Console code untouched, per the lane constraint. The prototype
simulates the console pipeline PC-side (Pillow-encoded real JPEGs,
an injected 123,456,789 ms console/PC clock offset, an injected
37 ms queue dwell) and runs the full life-cycle: embed at encode →
build WCF2 header → enqueue → **send-thread patch** → the project's
own reference parser (`lanes/simulator-v2/reference_parser.py`,
imported read-only) validates the patched packet under §2.6 → the
viewer-side parser recovers the segments.

Files: `prototype/comseg.py` (embed / patch / parse /
offset-estimator), `prototype/test_comseg.py`, full output in
`prototype/results.txt`. **Result: 17/17 checks PASS**, including:

- 30-frame round-trip: injected 37 ms queue dwell recovered with
  **0 ms error**; injected 21 ms encode segment recovered exactly.
- Min-filter estimator: the 123,456,789 ms clock offset cancels; a
  +15 ms injected transit spike is recovered as **15.00 ms** excess.
- A patched packet passes the reference parser's §2.6 validation
  and payload CRC — the §4 patch mechanism is consistent with the
  pinned CRC rules.
- **Old-decoder compatibility:** Pillow decodes a COM-carrying JPEG
  **pixel-identically** to the same frame without COM; wire cost
  measured at exactly **36 bytes**.
- Absence, foreign COM (skipped, ours found past it), corrupted COM
  (inner CRC ⇒ treated as absent, image still decodes), unknown
  future `com_version` (absent, not an error), header/COM
  cross-check mismatch (absent, frame still displays), unpatched
  sentinel (§4 fail-safe), and ticks straddling the 2³² wrap
  (segments exact: 20 / 37 / 58 ms) all behave per §6.
- 3,000 randomly mutated payloads: the parser never raises.

## 9. Exact PROTOCOL.md sections adoption would change

| PROTOCOL.md section | Change |
|---|---|
| §4 JPEG table, "Markers in stream" row | The "no embedded comments" line gains the single named exception: exactly one WCFX COM per §1 of this amendment, emitted during encode. JFIF APP0 unchanged; no EXIF/thumbnails/other comments still. |
| §2.2 | One sentence: the payload finalised at encode includes the COM with the send-start sentinel; §4-of-amendment patch completes it in the ring before send. |
| §2.3 `capture_tick_ms` row | Cross-reference: the same tick is duplicated in the COM as a cross-check; header remains authoritative for §2.5/§2.6 purposes. |
| §2.7 | Note the patch ordering: payload CRC is computed at enqueue over the sentinel payload, and **recomputed by the send thread after the §4 patch** — the CRC on the wire always covers the bytes on the wire. |
| §5.4 send-queue paragraph | The send thread's per-packet patch duty (§4) added; timeout/close behaviour unchanged. |
| §8 | Console log: nothing new required (governor logging already covers rung/drops). Viewer stats: COM-derived segment medians/p95, transit estimate (labelled), `com_invalid` counter, COM presence labelling per §6.4. |
| §9 conformance | Console checklist gains: emit COM per §1/§5, patch per §4. Viewer checklist gains: §6 parsing and the never-a-desync rule. Viewers that implement none of §6 remain conforming *viewers of the picture* but not of the amended diagnostics — see §10 Q3. |
| DECISIONS.md | New entry (D29): COM-segment timestamps adopted; four-tick set with the severability note; rejected alternatives (v3 header extension, flag bit, µs ticks, send-done) with one-line whys, in the log's house style. |

No changes to: §1 transport, §2.1/§2.4–§2.6/§2.8–§2.10, §3 (memory
table untouched), §5.1–§5.3/§5.5, §6 discovery, §7 config. The
32-byte header does not move; protocol **version stays 2** — that
is the entire point of putting the data inside the payload.

## 10. Compatibility story (complete)

| Pairing | Behaviour |
|---|---|
| New console → **old viewer** | Works, picture-identical. Framing is by `payload_len`; the COM is inside the payload and inside the payload CRC the console computed over it; every standard decoder (Pillow, the Witness tab's pure-Python decoder) skips COM segments by spec. The old viewer simply never knows. **Deployable console-first.** |
| Old console → **new viewer** | Works. COM absent ⇒ all COM-derived stats show "no data", stream and §2.6 handling untouched. **Deployable viewer-first.** |
| New → new, COM corrupt/foreign/future-version | Frame displays; that frame's diagnostics absent; `com_invalid` counts it. Never a desync, never a disconnect. |
| WCF1 console/viewer | Untouched by this amendment, as pinned (§2.10). |

Because both directions degrade to today's behaviour, adoption has
**no flag day**: console and viewer can ship in either order, in
separate packages, and a mixed fleet during rollout is fully
supported. This is the property the rejected v3-header alternative
(LATENCY.md §3, option 3) could not offer — every WCF2 viewer
rejects a version-3 header by design.

## 11. Open questions for the adoption decision (not for implementers)

- **Q1 — Send-start: in or severed?** This proposal recommends
  **in** (it is the only tick that separates rows 9 and 11). The
  severed variant is the S2 sketch exactly: three ticks, no §4
  patch, rows 9+11 stay a single relatively-measured lump. Nate's
  call, priced both ways above.
- **Q2 — Flag bit 4 (`EXT_TICKS`)?** Recommended **no** (§1). Only
  value is header-only tooling convenience.
- **Q3 — Viewer conformance:** must a conforming amended viewer
  implement §6, or is COM parsing a diagnostic extra? Recommended:
  parsing is REQUIRED for amended-viewer conformance (else the
  amendment's numbers exist on the wire and nobody reads them),
  while remaining, as ever, irrelevant to picture conformance.

## 12. Provenance

Grounded in: PROTOCOL.md (pinned, read in full — header §2.3, CRC
§2.7, markers §4, send path §5.4, one-way channel §1.3),
DECISIONS.md (D1–D28), `lanes/s2-latency/LATENCY.md` §3 (the
original sketch this refines), `lanes/s6-latency/LATENCY-MODEL.md`
(rows 9/11, §5 gap table — the terms §7 maps to), and the half-res
amendment's proposal format. No protocol document was edited; no
console tree was touched; the prototype is PC-side only and its
results are simulator results, labelled as such wherever cited.
