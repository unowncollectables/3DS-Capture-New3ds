# WCF2 — Final Stream Protocol Specification

**Status:** PINNED. This is the complete, normative specification of the
wire protocol between the 3DS capture sysmodule ("console") and the PC
viewer ("viewer"). An implementer on either side must never need to ask
a question: every field, value, timeout, and state transition is fixed
here. Where a value could have been chosen several ways, this document
chooses one and `DECISIONS.md` (same folder) records the rejected
alternative.

**Governing documents:** `~/workspace/3ds-capture/DESIGN.md` (§3.2
platform facts, §3.3 components, §4.1 hard budgets, §4.2 discovery stack)
and `~/workspace/3ds-capture/spike/SPIKE-NOTES.md` (WCF1, the proven
predecessor this protocol succeeds). If this document and DESIGN.md ever
disagree on a budget or safety fact, DESIGN.md wins and this document is
in error; on wire-format facts, this document wins.

**Conventions:**

- All multi-byte integers are **little-endian (LE)** unless stated
  otherwise. All offsets are in bytes, zero-based.
- "MUST / MUST NOT / MAY" are normative. Reserved bits and bytes MUST be
  sent as zero and MUST be ignored on receipt (except where a validation
  rule below says otherwise).
- Protocol version number for WCF2 is **2** everywhere a version appears.
- Time values are milliseconds (ms) unless stated otherwise. Timers are
  monotonic; wall-clock time is never used on the wire except the
  wrapping `capture_tick_ms` field (§2.3), which is only for relative
  jitter display.

---

## 1. Transport overview

| Channel | Transport | Port | Direction | Purpose |
|---|---|---|---|---|
| Data | TCP | **39733** (console-configurable, §7) | console → viewer | WCF2 frame packets (§2) |
| Discovery | UDP | **39734** (fixed, not configurable) | viewer → console probe; console → viewer response | Locating the console (§6) |

1.1. The console runs exactly two listeners once networking is up: a TCP
listener on the data port and a UDP socket on 39734. Both exist whether
or not a viewer is connected. The UDP listener MUST keep answering
probes while a data connection is active (§6.1); discovery never
disturbs a live stream.

1.2. The data connection is **one viewer at a time**. If a second TCP
connection arrives while one is active, the console accepts it and
immediately closes it. The active connection is never pre-empted.

1.3. The data channel is **strictly one-way at the application layer**:
the console sends frame packets; the viewer sends nothing. A connecting
TCP socket *is* the subscription request — there is no handshake
message, no hello packet, and no upstream command in WCF2. The first
bytes on a fresh connection are the first frame packet's header. The
console MUST discard any bytes a viewer sends on the data socket
without interpreting them. (Version negotiation needs no handshake:
discovery carries the version (§6), and every frame header carries it
again (§2.3).)

1.4. Both endpoints MUST set `TCP_NODELAY` on the data socket. The
console MUST set a per-`send()` timeout of **250 ms** (§5.4); a viewer
that stops reading therefore kills its own connection within one
timeout instead of back-pressuring the encoder.

1.5. Encoding runs **only while a viewer is connected**. With no data
connection, the console captures nothing, encodes nothing, and spends
no streaming CPU (DESIGN §5.4 posture).

---

## 2. Frame packet format (data channel)

A frame packet is a **32-byte header** followed immediately by exactly
`payload_len` bytes of one complete JPEG image. Packets are concatenated
on the TCP stream with no padding, no separator, and no per-packet
trailer. Framing is recovered solely from `header_len` + `payload_len`.

### 2.1 The one-JPEG-per-frame rule (settled — see DECISIONS.md D1)

The payload is **one complete, self-contained baseline JPEG per frame**
(JFIF stream, SOI `FF D8` … EOI `FF D9`). Slices (§3) are an
*encode-side* construction unit only: the encoder consumes the frame in
32-line slices, but the JPEG entropy stream is continuous across slice
boundaries and the payload is emitted **only when the frame is
complete**. There is no per-slice packet, no per-slice JPEG, and no
partial-frame payload in WCF2. A frame that is aborted mid-encode (§3.4)
produces **no bytes at all** on the wire.

Consequences an implementer can rely on:

- Any standard JPEG decoder decodes any payload, standalone.
- A dropped frame is a clean gap in `frame_counter` (§2.3), never a
  torn image.
- The viewer needs no reassembly state beyond "read header, read
  `payload_len` bytes, decode."

### 2.2 Why `payload_len` is knowable before sending

Because the payload is one JPEG, its length is known only when encoding
finishes. The console therefore encodes into the fixed staging buffer
(§3.3), and only after a successful finish does it enqueue
header + payload to the send ring. The header is constructed at enqueue
time, never streamed ahead of the payload. TCP ordering does the rest.

### 2.3 Header layout — 32 bytes, byte by byte

| Offset | Size | Field | Type | Pinned value / rule |
|---|---|---|---|---|
| 0 | 4 | `magic` | ASCII | `"WCF2"` = `57 43 46 32` |
| 4 | 1 | `version` | u8 | `2` |
| 5 | 1 | `header_len` | u8 | `32` |
| 6 | 1 | `screen_id` | u8 | `0` = top (400×240), `1` = bottom (320×240). No other value is ever sent in WCF2. |
| 7 | 1 | `flags` | u8 bitfield | See §2.4. |
| 8 | 4 | `frame_counter` | u32 LE | Per-screen counter, §2.5. |
| 12 | 1 | `slice_index` | u8 | **`0`, always.** Present so the layout is a strict superset of a future sliced-payload revision; in WCF2 the payload is never sliced on the wire (§2.1). Receivers MUST validate `== 0` (§2.6). |
| 13 | 1 | `slice_count` | u8 | Number of encode slices the frame was built from: **`8`** for every 240-line frame (§3.1). Informational; receivers MUST NOT use it for framing. |
| 14 | 1 | `quality` | u8 | The actual libjpeg quality (1–100) this frame was encoded at. Always one of the ladder qualities in §5.2 (80, 70, 55, 40) in a conforming stream. |
| 15 | 1 | `colour_format` | u8 | **`0`** = baseline JPEG, YCbCr, 4:2:0 (§4). All other values reserved; receivers MUST reject a frame with any other value (§2.6). |
| 16 | 2 | `width` | u16 LE | `400` for `screen_id` 0; `320` for `screen_id` 1. |
| 18 | 2 | `height` | u16 LE | `240` for both screens. |
| 20 | 4 | `payload_len` | u32 LE | JPEG byte count following this header. Range: `1 … 163840` for a video frame; `0` is legal **only** with the `STREAM_END` flag (§2.4). |
| 24 | 4 | `capture_tick_ms` | u32 LE | Console monotonic millisecond tick at the moment this frame's capture began. Wraps at 2³² ms (~49.7 days); receivers MUST use wrapping subtraction if they use it at all. Display/jitter aid only; never used for framing, pacing, or drop detection. |
| 28 | 4 | `payload_crc32` | u32 LE | CRC-32 of the payload bytes only (§2.7). `0` when `payload_len == 0`. |

Total: 4+1+1+1+1+4+1+1+1+1+2+2+4+4+4 = **32 bytes**. ✔

### 2.4 Flags (offset 7)

| Bit | Name | Meaning |
|---|---|---|
| 0 | `DROP_BEFORE` | Set iff at least one frame for this same screen consumed a `frame_counter` value (§2.5) but was never sent, since the last frame sent for this screen. Redundant with the counter gap; set anyway so a viewer can flag drops without tracking history. |
| 1 | `CONFIG_CHANGED` | Set on the first frame for this screen after any of {dimensions, quality rung, screen enable set} changed since the previous frame for this screen. Also set on the very first frame of each screen on each connection. |
| 2 | `STREAM_END` | Console is about to close the connection cleanly (module shutdown / config reload). This packet MUST have `payload_len == 0`, `quality == 0`, and carries no image. A viewer receiving it transitions per §6.4 as for a disconnect, but MUST NOT treat it as an error. |
| 3–7 | — | Reserved. Send 0, ignore on receipt. |

### 2.5 `frame_counter` semantics (drop detection depends on this — read exactly)

- There is one independent counter per screen.
- A counter value is **consumed when capture of a new frame for that
  screen begins** — not when it is sent.
- The counter increments by exactly 1 per capture begun, including
  captures that are later aborted mid-encode (§3.4) or dropped at the
  send queue (§5.4). Those losses are therefore visible to the viewer
  as counter gaps.
- Frames that are never begun — because the governor's pacing (§5.3)
  did not schedule one — do **not** consume a value. Pacing is not a
  drop and MUST NOT be reported as one.
- Counters start at `0` at module start (the first capture begun for a
  screen consumes `0`) and persist across viewer connections. A viewer
  joining mid-session MUST NOT expect the first counter it sees to be
  `0`, and MUST NOT treat a non-zero first value as an error. Counters
  wrap modulo 2³²; gap computation MUST use wrapping arithmetic:
  `gap = (received - last_received - 1) mod 2³²`, and a `gap` greater
  than 2³¹ MUST be treated as "counter reset / desync", not as that
  many dropped frames.

### 2.6 Receiver validation and the resync rule

On every packet the viewer MUST check, in this order:

1. `magic == "WCF2"`. 
2. `version == 2`.
3. `header_len == 32`.
4. `screen_id ∈ {0, 1}` and `width`/`height` match the pinned pair for
   that screen (§2.3).
5. `slice_index == 0`, `colour_format == 0`.
6. `payload_len ≤ 163840` (the §3.3 maximum), and `payload_len == 0`
   only if `STREAM_END` is set.
7. After reading the payload: `payload_crc32` matches (§2.7).

Failure handling is deliberately asymmetric:

- A **CRC mismatch (rule 7 only)**: discard that frame's payload (do
  not display it), count one corrupt frame, and continue — framing is
  intact because `payload_len` was still honoured to reach the next
  header.
- A **failure of any of rules 1–6**: the stream is desynchronised and
  TCP offers no way to re-scan for the next header reliably. The viewer
  MUST close the connection and re-enter discovery (§6.4). It MUST NOT
  attempt byte-scanning resync.
- A JPEG **decode failure** of a CRC-valid payload: discard the frame,
  count it, continue. (CRC-valid but undecodable means an encoder bug,
  not stream damage; the next frame is unaffected because every payload
  is independent.)

### 2.7 CRC-32 parameters

IEEE 802.3 CRC-32, reflected, polynomial `0xEDB88320`, initial value
`0xFFFFFFFF`, final XOR `0xFFFFFFFF` — i.e. exactly zlib's `crc32()`.
Test vector: `crc32("123456789") == 0xCBF43926`.

The CRC covers the payload only, not the header. Header integrity is
covered by the sanity rules in §2.6 plus the payload CRC anchoring the
packet boundary; a corrupted header fails rules 1–6 and costs the
connection, which is the honest price of a length-prefixed TCP protocol
(see DECISIONS.md D4).

### 2.8 Worked header example (packing test vector)

A top-screen frame: counter 1, no flags, quality 80, payload the 9
bytes `"123456789"` (standing in for a JPEG, for CRC/packing
verification only), `capture_tick_ms` 1000:

```
offset  bytes (hex)        field
0       57 43 46 32        "WCF2"
4       02                 version
5       20                 header_len = 32
6       00                 screen_id = top
7       00                 flags
8       01 00 00 00        frame_counter = 1
12      00                 slice_index
13      08                 slice_count
14      50                 quality = 80
15      00                 colour_format
16      90 01              width = 400
18      F0 00              height = 240
20      09 00 00 00        payload_len = 9
24      E8 03 00 00        capture_tick_ms = 1000
28      26 39 F4 CB        payload_crc32 = 0xCBF43926
```

Full 32-byte sequence:
`57 43 46 32 02 20 00 00 01 00 00 00 00 08 50 00 90 01 F0 00 09 00 00 00 E8 03 00 00 26 39 F4 CB`

### 2.9 Forward-compatibility rule

If a future revision sets `header_len > 32`, a WCF2 viewer reading it
will already have failed rule 2 (`version`) first, so no WCF2 viewer
ever has to skip an extended header. `header_len` exists so that
failure is clean and diagnosable, not as an extension mechanism a WCF2
receiver must implement.

### 2.10 Relationship to WCF1

WCF1 (spike: 20-byte header `"<4sIIII"` — magic, width, height,
format 1 = BGR8-rotated, payload length — followed by 288,000 raw
bytes, TCP 39733) is **not** spoken by a WCF2 console and a WCF2 viewer
is **not** required to decode it. The port (39733) and the lineage are
shared; the wire format is not backward compatible, deliberately: raw
BGR8 caps at ~3–6 fps (DESIGN §3.2) and exists only as the spike's
proof-of-pipeline. A viewer that sees magic `"WCF1"` on connect SHOULD
report "legacy WCF1 console — update the console module" rather than a
generic parse error. (Magic is the first 4 bytes in both protocols, so
this discrimination is always possible.)

---

## 3. Slice geometry and the memory ceiling

### 3.1 Slice definition

- A **slice is 32 consecutive display lines** of one screen, in display
  order (top line first), in **upright display orientation**. All
  framebuffer de-rotation and colour conversion happens console-side,
  before or during slicing; nothing rotated or raw ever reaches the
  encoder's output or the wire. (WCF1's rotated-BGR8 quirk does not
  carry over.)
- Slices per frame: lines [0–31], [32–63], …, [192–223], [224–239] —
  **8 slices**, the first 7 of 32 lines and the last of **16 lines**.
  This holds for both screens (both are 240 lines tall). `slice_count`
  in the header is therefore always 8 (§2.3).
- 32 lines is a multiple of the 16-line MCU row height of 4:2:0 JPEG
  (§4), so every full slice is exactly 2 MCU rows and the encoder never
  splits an MCU across a yield point. The 16-line final slice is
  exactly 1 MCU row.
- Slice width is the screen width: 400 (top) / 320 (bottom).

### 3.2 Slice buffers

The encoder pipeline per frame is: capture slice *k* into a slice
buffer → convert to RGB888 scanlines in place in the second buffer →
feed to the JPEG encoder (`jpeg_write_scanlines` or equivalent) → move
to slice *k+1*. Two buffers, ping-pong, sized for the larger (top)
screen and reused for the bottom screen:

| Buffer | Size computation | Bytes |
|---|---|---|
| Slice buffer A | 400 px × 32 lines × 3 B (RGB888 staging — the worst case; an RGB565 source occupies 400×32×2 = 25,600 of it) | 38,400 |
| Slice buffer B | same | 38,400 |
| **Slice subtotal** | | **76,800** |

Both screens are encoded by the **single** encoder, serially — top and
bottom are never encoded simultaneously, so no second buffer set
exists. The bottom screen reuses the same pair (its slices need only
320×32×3 = 30,720 bytes of each).

### 3.3 JPEG staging, send ring, and the total budget

| Allocation | Size | Rule |
|---|---|---|
| Slice buffers (§3.2) | 76,800 B | Fixed at init. |
| JPEG staging buffer | **163,840 B (160 KiB)** | Holds one complete encoded frame. Defines `MAX_PAYLOAD = 163840`. If an encode would overflow it, the frame is aborted (§3.4) — the buffer never grows and is never reallocated. |
| Send ring | **262,144 B (256 KiB)** | Byte ring holding whole enqueued packets (header + payload). Frames are enqueued atomically: if a complete packet does not fit in the ring's free space, the frame is dropped at the queue (§5.4), never partially enqueued. At the largest realistic frame (~40 KB at q80, DESIGN §3.2) the ring holds ~6 frames; at the 160 KiB maximum it holds 1. |
| JPEG encoder workspace | ≤ 65,536 B | The compression object's internal tables/buffers, allocated once at init from the module arena. |
| Socket + discovery buffers | 8,192 B | Includes the 12-byte probe/response working space (§6). |
| Log buffer | 16,384 B | DESIGN §0.4's SD-card log staging. |
| Counters, governor state, misc | 4,096 B | — |
| **Total** | **596,992 B ≈ 0.57 MiB** | **Ceiling (DESIGN §4.1): 1,572,864 B (1.5 MiB). Headroom: ~0.93 MiB, unspent on purpose.** |

Binding rules:

- **All** of the above is allocated once at module init, from a single
  static arena. There is **no per-frame heap allocation** and no
  allocation whose size depends on a ladder rung (§5). Changing rungs
  changes only pacing and the quality parameter — never memory.
- The 1.5 MiB ceiling is a ceiling on the *sum*, and the table above is
  the entire sum. Any future buffer not in this table is a design
  change to DESIGN §4.1, not an implementation detail.
- 160 KiB staging is sized against the ladder's maximum quality (80,
  §5.2): a 400×240 frame at q80 is ~15–40 KB for real content
  (DESIGN §3.2); 160 KiB is ≥ 4× that. The overflow-abort rule, not the
  buffer size, is the guarantee for pathological (pure-noise) frames —
  and an overflow abort is also a governor step-down signal (§5.3), so
  the system self-corrects instead of repeatedly aborting.

### 3.4 Mid-encode abort

Between slices (never inside one), the encoder checks two abort
conditions:

1. **Staging overflow predicted/actual** — the encoder's output sink
   reports the staging buffer full.
2. **Frame deadline exceeded** — elapsed time since capture began
   exceeds **2 × the current rung's top-screen frame interval** (§5.2;
   e.g. 66 ms at 30 fps, 200 ms at 10 fps). Bottom-screen frames use
   the same 2× rule against the *top* interval of the current rung
   (one deadline rule, not two).

On abort: the partial JPEG in staging is discarded in full, **no bytes
are sent**, the consumed `frame_counter` value becomes a visible gap
(§2.5), `DROP_BEFORE` is set on the next sent frame for that screen,
an abort counter increments, and the governor is notified (§5.3). The
encoder returns to a clean state ready for the next scheduled frame —
an abort must never poison subsequent encodes.

### 3.5 Yielding

Between slices the encoder thread MUST yield (sleep 0 / thread yield)
so the OS and the game get the core back in bounded quanta — this is
what makes sliced encoding a good neighbour (DESIGN §3.3). A single
slice's capture+convert+encode is the largest uninterruptible unit of
streaming work.

---

## 4. JPEG encoding parameters (all pinned)

Every payload MUST be produced with exactly these parameters; the
viewer's decoder assumptions depend on them.

| Parameter | Pinned value |
|---|---|
| Codec | JPEG, **baseline DCT, sequential** (SOF0). Progressive and arithmetic coding are forbidden. |
| Library behaviour | libjpeg-family API semantics (`jpeg_set_defaults` + the overrides below). Any encoder producing byte-conformant baseline streams with these parameters is acceptable. |
| Input colour space | RGB888 scanlines, upright, top line first (§3.1). |
| Stored colour space | YCbCr. |
| Chroma subsampling | **4:2:0** — component sampling factors: Y 2×2, Cb 1×1, Cr 1×1. Both screen widths (400, 320) and the height (240) are multiples of 16, so no edge padding blocks exist. |
| Quality | The rung quality (§5.2), applied with force-baseline = true. No per-frame quality variation outside the ladder. |
| Huffman tables | Standard (Annex K) tables; **optimised Huffman OFF** (the optimisation pass costs a second full pass over the coefficients — CPU the budget does not have — for a few percent of size). |
| Restart markers | **None** (`restart_interval = 0`). The payload is emitted only when complete (§2.1), so restart markers would buy resynchronisation nobody can use. |
| Markers in stream | The encoder's default JFIF APP0 header is permitted and expected. No EXIF, no thumbnails, no embedded comments. The payload MUST begin `FF D8` and end `FF D9`; a viewer MAY sanity-check these but MUST frame by `payload_len`, never by marker scanning. |
| MCU geometry | 16×16 (4:2:0). One full slice = 2 MCU rows; the final slice = 1 MCU row (§3.1). |

Viewer decoding: any conformant JPEG decoder (the Witness viewer's
Python stack included) decodes every payload with no WCF2-specific
settings. Decoded output is an upright image of `width`×`height` —
**no rotation, no channel swap, no post-processing is required or
permitted** to obtain the correct picture. (Contrast WCF1, where the
viewer owned rotation and BGR→RGB conversion; in WCF2 that work moved
to the console, once, in the slice converter.)

---

## 5. The adaptive ladder and governor

The governor's job (DESIGN §3.3, §4.1): hold the stream inside
**≤ 25% of one core averaged over any 1-second window** and inside the
§3.3 memory ceiling, by shedding load in a fixed order — bottom-screen
rate first, then quality, then frame rate — and **never** by spending
more CPU or memory. Dropped frames are normal operation.

### 5.1 Threads

Exactly two streaming threads exist: one **capture/encode thread** and
one **send thread** (drains the §3.3 ring). The governor runs on the
capture/encode thread's evaluation tick (§5.3). No rung change ever
creates a thread, a buffer, or a second encoder.

### 5.2 The ladder — exact rungs

| Rung | Top fps | JPEG quality | Bottom fps | Notes |
|---|---|---|---|---|
| **R0** (ceiling) | 30 | 80 | 10 | The DESIGN §4.1 target posture. Never exceeded in any dimension. |
| **R1** | 30 | 70 | 5 | First shed: bottom rate halved, quality −10. |
| **R2** | 20 | 70 | 5 | Frame rate shed. **Starting rung** (§5.5). |
| **R3** | 20 | 55 | 2 | Quality shed. |
| **R4** | 15 | 55 | **0 (off)** | Bottom screen off entirely. |
| **R5** (floor) | 10 | 40 | **0 (off)** | Minimum service. The governor never goes below this; if even R5 cannot be held, frames are dropped (§3.4, §5.4) and the rung stays R5. |

Properties:

- The rung set is closed. There is no rung with top fps > 30, quality
  > 80, or bottom fps > 10, and no mechanism in this protocol can
  create one. This is how the ladder "never exceeds the §4.1 ceilings"
  is enforced structurally rather than by vigilance: fps and quality
  only ever take values from this table, and memory (§3.3) does not
  depend on the rung at all.
- Shed order, reading the table top to bottom, is exactly DESIGN's:
  bottom rate moves first (R0→R1), then quality (R0→R1, R2→R3), then
  frame rate (R1→R2, R3→R4, R4→R5 interleaved with the remaining
  quality step). Bottom is fully off before the final fps/quality
  floor is reached.
- **Bottom fps** means: at most that many bottom frames are *begun* per
  second, scheduled in the slots defined in §5.3. Bottom frames are
  encoded only in gaps where no top frame is due — the top screen has
  strict scheduling priority, and a due top frame is never delayed by
  a bottom encode.
- **Config caps** (`config.txt`, DESIGN §0.4: target frame-rate cap,
  JPEG quality default, screen selection) act as a *ceiling filter* on
  the table: a rung is **ineligible** if its top fps exceeds the
  configured fps cap or its quality exceeds the configured quality cap.
  The governor operates on the eligible sub-ladder only. If the bottom
  screen is disabled in config, bottom fps is 0 at every rung. Defaults
  (no config): cap 30 fps, cap quality 75, top screen only — i.e.
  R0 (q80) is ineligible under the default quality cap, so the
  effective ceiling is R1 (the ladder ceiling set by the R1 rung's
  quality), and bottom frames flow only when config selects
  `screens=bottom|both`. Config can only ever lower the ceiling, never raise
  it above R0. *(Corrected 2026-12-11, Shift 2 DOC-FIX: this sentence
  previously read "cap quality 80, both screens enabled — i.e. the
  full ladder"; that text was stale — the shipped code, ARCHITECTURE
  §5 and the shipped `config.txt` have always defaulted to quality 75
  + top-only. Behaviour never changed. See DECISIONS.md D28.)*

### 5.3 Governor signals and evaluation

The governor evaluates every **500 ms** (the "evaluation tick"), using
these signals, all measured by the module itself:

| Signal | Definition |
|---|---|
| `cpu_frac` | Trailing-1-second CPU fraction of one core spent in capture + conversion + encode (the capture/encode thread's busy time, timed with a monotonic clock around those phases only — send waits and yields are excluded), summed over the trailing 1000 ms and divided by 1000. This is DESIGN §4.1's own accounting definition. |
| `backlog` | Send-ring occupancy at the tick: bytes enqueued ÷ 262,144. |
| `queue_drops` | Frames dropped at the send ring (§5.4) during the trailing 1000 ms. |
| `aborts` | Mid-encode aborts (§3.4) during the trailing 1000 ms. |

**Step-down** — evaluated at each tick; at most **one** rung per tick:

| Trigger (any one suffices) | Class |
|---|---|
| `cpu_frac > 0.40` | hard |
| `backlog > 0.75` at **two consecutive** ticks | hard |
| `queue_drops ≥ 3` in the trailing window | hard |
| `aborts ≥ 1` in the trailing window | hard |
| `cpu_frac > 0.25` (the §4.1 ceiling) | soft |
| `backlog > 0.50` | soft |

On any trigger: move down exactly one rung (if not already at the
floor), **clear the step-up good-time accumulator to zero**, and set
the post-step-down dwell (§5.4 hysteresis) running. Hard and soft
triggers have identical effect in WCF2 — the classes exist so the log
(§8) records *why* a step happened. At the floor (R5), triggers change
nothing except the log; load is shed by dropping frames instead.

**Step-up** — all conditions, simultaneously and continuously:

- `cpu_frac ≤ 0.15` **and** `backlog ≤ 0.10` **and** `queue_drops == 0`
  **and** `aborts == 0`, sustained for **10 consecutive seconds**
  (twenty consecutive clean ticks accumulate "good time"; any tick
  failing any condition resets good time to zero), **and** the
  post-step-down dwell (below) has expired.

Then: move up exactly one rung, reset good time to zero. One step per
10 good seconds, maximum.

### 5.4 Hysteresis — why the ladder cannot oscillate

Three independent mechanisms, all pinned:

1. **Asymmetric thresholds.** Step-down fires above 25% CPU; step-up
   requires ≤ 15% CPU. The 10-point dead band between them means a
   workload sitting at the boundary satisfies neither side's *up*
   condition while occasionally tripping *down* — the ladder settles at
   or below the sustainable rung, never straddles it.
2. **Asymmetric timing.** Step-down is immediate (next tick, ≤ 500 ms
   after a trigger). Step-up needs 10 *consecutive clean* seconds.
   Worst-case oscillation period is therefore > 10 s with a single-rung
   amplitude — and mechanism 1 makes even that unreachable in steady
   state: good time is accumulated **at the current rung**, and
   stepping up raises cost, so the first tick at the new rung that
   exceeds 25% starts stepping back down within 500 ms, while the
   next step up is always a full 10 clean seconds away. Sustained
   flip-flopping would require the workload itself to alternate on a
   > 10 s period, in which case following it is correct behaviour, not
   oscillation.
3. **Post-step-down dwell.** After any step-down, no step-up may occur
   for **10 seconds**, regardless of signals. This prevents a step-down
   caused by a transient spike from being instantly undone.

**Send-queue behaviour (the network half of the governor):** the send
thread drains the ring FIFO. Each `send()` has a 250 ms timeout
(§1.4); on timeout or socket error the console closes the data
connection, empties the ring, and returns to listening — a stalled
network ends the session rather than accumulating latency. The encoder
never blocks on the ring: enqueue-or-drop (§3.3) is the only
interaction. A viewer therefore always sees recent frames or a closed
connection, never a stream seconds behind live.

**Frame pacing:** at a rung with top fps *F*, top frames are begun at
most every `floor(1000 / F)` ms. If an encode overruns its slot, the
next frame begins immediately when the encoder is free — missed beats
are **skipped, never caught up** in a burst. Bottom frames are begun
only when (a) the rung's bottom fps admits one (same pacing rule with
its own interval), (b) no top frame is due or in progress, and
(c) at least one full top-frame interval has elapsed since the last
bottom frame began. Bottom can therefore starve under load before any
governor trigger fires; that is intended (it is the cheapest shed).

### 5.5 Session start

On each new data connection the governor starts at **R2** (20 fps,
q70, bottom 5) with good time at zero — a known-safe posture that
protects the game in the first seconds — and steps up toward the
eligible ceiling only via §5.3's 10-clean-seconds rule. A session that
can sustain R0 reaches it ~20 s after connect. Reconnection does not
resume the previous session's rung; every connection restarts at R2.

---

## 6. Discovery

Discovery is how the viewer finds the console's data port without the
user typing an IP (DESIGN §4.2). It implements the coordinator pin
exactly: probe on **UDP 39734**, data on **TCP 39733**.

### 6.1 Console-side probe protocol

The console listens on UDP 39734 whenever networking is up (streaming
or not, viewer connected or not).

**Probe packet — exactly 9 bytes:**

| Offset | Size | Content |
|---|---|---|
| 0 | 5 | ASCII `"WCFP?"` = `57 43 46 50 3F` |
| 5 | 4 | `nonce` — 4 opaque bytes chosen by the viewer (§6.3) |

**Response packet — exactly 12 bytes**, sent by unicast UDP to the
probe's source IP **and source port**:

| Offset | Size | Content |
|---|---|---|
| 0 | 5 | ASCII `"WCFP!"` = `57 43 46 50 21` |
| 5 | 4 | `nonce` echo — the probe's 4 nonce bytes, **verbatim** |
| 9 | 2 | TCP data port, u16 LE — the port the console is *actually* listening on (§7; `39733` = `35 9B` unless reconfigured) |
| 11 | 1 | Protocol version, u8 = `2` |

Console rules:

- A datagram is a probe iff its length is **exactly 9** and its first
  5 bytes are `"WCFP?"`. Anything else is silently discarded. (No error
  replies, ever — the UDP port is not an oracle.)
- The nonce is **opaque**: the console never interprets, byte-swaps, or
  validates it; it copies the 4 bytes. (Byte order of the nonce is
  therefore the viewer's private choice; §6.3 pins the viewer's side.)
- Rate limit: at most **one response per source IP per 50 ms**;
  excess probes from that IP are silently discarded. There is no other
  limit — a /24 sweep (§6.3) from one viewer IP is 254 probes from a
  single source but to *this* console only one of them is addressed to
  it, so the sweep is unaffected.
- The console **never initiates** discovery traffic: no beacons, no
  announcements, no broadcast of any kind in WCF2. It only answers.
  (Broadcast as an optional extra is addressed in §6.5.)

Worked example — nonce bytes `EF BE AD DE`, default port, version 2:

- Probe: `57 43 46 50 3F EF BE AD DE`
- Response: `57 43 46 50 21 EF BE AD DE 35 9B 02`

### 6.2 What the viewer does with a response

A response is **valid** iff: length exactly 12, magic `"WCFP!"`, nonce
echo byte-equal to the nonce of the currently outstanding probe round
(§6.3), advertised port ≠ 0, and version == 2. On a valid response the
viewer uses the **source IP** of the datagram and the **advertised
port from the packet** (not an assumed 39733) as the connect target.

- Version ≠ 2 in an otherwise valid response: the viewer MUST NOT
  connect; it records "a capture console answered but speaks protocol
  version N" and treats the current state as failed (§6.4 transitions),
  surfacing that message if it reaches manual entry. This is a
  diagnosable mismatch, not a silent no-answer.
- Responses with a stale/wrong nonce, wrong length, or wrong magic are
  ignored without any state change. Late responses arriving after the
  state that sent their probe has exited are ignored (their nonce no
  longer matches the outstanding round, or no round is outstanding).

### 6.3 Viewer-side nonce and sweep construction

- One nonce per **probe round**: a fresh 32-bit value from the OS
  random source, written LE (the LE choice is view-internal since the
  console echoes verbatim; it is pinned here so two viewer builds
  behave identically in logs). Retries within a round reuse the round's
  nonce, so a slow reply to attempt 1 still validates during attempt 3.
  Every new round (a new state entry, a sweep retry) MUST use a new
  nonce.
- The nonce is a **staleness/cross-talk guard, not a security
  mechanism**. Discovery is unauthenticated and LAN-scoped by design;
  anyone on the LAN can answer a probe, which is why last-known-IP is
  only *persisted* after a validated frame stream (§6.4), never on a
  probe response alone.

### 6.4 Viewer discovery state machine (normative)

States: `IDLE`, `TRY_LAST_KNOWN`, `SWEEP`, `CONNECTING`, `STREAMING`,
`MANUAL_ENTRY`. The viewer is in exactly one state at a time. Manual
entry (§6.4.6) is reachable from **every** state by user action and
cancels whatever the state was doing — the always-works floor of
DESIGN §4.2 is a UI guarantee, not just a fallback state.

#### 6.4.1 `IDLE`

- Entry: viewer start, user disconnect, or auto-reconnect exhaustion
  (§6.4.5).
- On a connect request (viewer start counts as one, if the viewer is
  configured to auto-connect): if a persisted last-known IP exists →
  `TRY_LAST_KNOWN`; otherwise → `SWEEP`.

#### 6.4.2 `TRY_LAST_KNOWN`

- Target: the persisted last-known IP.
- Send a probe (§6.1) to `last_known_ip:39734` at t = 0, 300, 600 ms
  (3 probes, one round, one nonce). Listen until t = 1000 ms.
- Valid response (§6.2) → `CONNECTING` with origin = LAST_KNOWN.
- Version-mismatch response → `MANUAL_ENTRY`, with the version message
  shown.
- Timeout with no valid response → `SWEEP`.

#### 6.4.3 `SWEEP`

- Address set: for the viewer's own primary LAN interface, the /24
  containing the viewer's IPv4 address — addresses `.1` through `.254`,
  excluding the viewer's own address. (`.0` and `.255` are never
  probed as unicast destinations.) If the viewer machine has multiple
  active IPv4 interfaces, sweep each interface's /24 **sequentially, in
  OS interface order**, each as its own round; the rules below apply
  per round.
- Send probes at **64 per second** (one every ~15.6 ms; full /24 in
  ~4 s), one round nonce for the whole round. Continue listening until
  **1500 ms after the last probe of the round was sent**.
- First valid response → stop sending immediately, → `CONNECTING`
  with origin = SWEEP. (Further responses are ignored per §6.2.)
- Version-mismatch response → remember the message, keep sweeping
  (another console may answer correctly); if the round ends with only
  a mismatch, → `MANUAL_ENTRY` with the message.
- Round ends with no valid response: if this was the first sweep
  round, run **one** more round (new nonce, same address set and
  timing). If the second round also finds nothing → `MANUAL_ENTRY`.
- Rationale for the rates: 64/s is fast enough to feel instant
  (~5.5 s worst case per round including the listen tail) and slow
  enough to be invisible to the LAN and to a sysmodule answering one
  probe addressed to it. The sweep is unicast throughout — it does not
  depend on AP broadcast relay or on the PC's broadcast egress
  interface, the two Witness failure suspects (DESIGN §4.2).

#### 6.4.4 `CONNECTING`

- TCP connect to (target IP, advertised port) with a **1500 ms**
  connect timeout.
- On connect: wait up to **2000 ms** for the first complete frame
  header, and validate it by §2.6 rules 1–6.
- First header valid → `STREAMING`, and **only now** persist the
  target IP as the last-known IP (overwriting the old value). A host
  that merely answers probes or opens TCP but never sends a valid
  WCF2 frame is never persisted — this is what stops a wrong device
  that happens to sit on 39733 from poisoning last-known.
  (Persisting additionally requires the first full frame's CRC to
  pass; header-only validation earns `STREAMING`, the first CRC-valid
  frame earns persistence. If the connection dies before any CRC-valid
  frame, last-known is left unchanged.)
- Any failure (refused, timeout, invalid header, early close):
  - origin = LAST_KNOWN → `SWEEP` (the remembered address is stale;
    go find the console properly).
  - origin = SWEEP → `MANUAL_ENTRY` (discovery found something that
    would not stream; do not loop the sweep).
  - origin = MANUAL → stay in `MANUAL_ENTRY`, show the error.

#### 6.4.5 `STREAMING`

- Normal operation per §2. The viewer displays each screen's latest
  CRC-valid, decode-successful frame, tracks per-screen counter gaps
  as the drop statistic, and shows fps/bytes-per-second derived from
  received frames.
- On connection loss (EOF, socket error, §2.6 rules 1–6 failure, or a
  `STREAM_END` packet): if the disconnect was user-initiated →
  `IDLE`. Otherwise → `TRY_LAST_KNOWN` **once** (auto-reconnect: the
  console may have rebooted or its lease may have moved); if that
  chain falls through to `MANUAL_ENTRY`, auto-reconnect stops and the
  viewer waits for the user. There is no infinite reconnect loop in
  any path.
- A single CRC failure or JPEG decode failure does **not** leave
  `STREAMING` (§2.6).

#### 6.4.6 `MANUAL_ENTRY`

- The viewer shows an IP text field (prefilled with the last-known IP
  if one exists, else empty), a Connect button, and any diagnostic
  message the transitions above supplied.
- Input is an **IPv4 literal only** (dotted quad, each octet 0–255).
  Hostnames are not resolved in WCF2's viewer — one less failure mode
  between the user and the floor that always works. Invalid input is
  rejected in the UI without any state change or network traffic.
- Connect → probe first? **No.** Manual entry goes straight to
  `CONNECTING` with origin = MANUAL and port **39733** (there is no
  probe response to advertise a different port; if the console was
  reconfigured to a non-default data port, manual entry is out of
  scope for finding it — the user restores the default in
  `config.txt`. See §7.) Manual success persists last-known exactly
  as §6.4.4 specifies.
- Manual entry is also a **standing UI element**, not only a state:
  in `TRY_LAST_KNOWN`, `SWEEP`, and `CONNECTING` the IP field and
  Connect button remain visible and usable, and using them cancels
  the in-progress state and enters `CONNECTING` (origin = MANUAL).
  Automated discovery never holds the user hostage.

### 6.5 Broadcast — optional extra, never load-bearing

Per DESIGN §4.2, broadcast failed the Witness on every run
(discrx = 0) and nothing in WCF2 may depend on it. Concretely:

- The console sends **no** broadcast traffic and requires none (§6.1).
- A viewer MAY, at the start of a `SWEEP` round, send **one additional
  probe** addressed to the /24 broadcast address (`.255`) of the swept
  subnet, using the round's nonce. A console that hears it answers it
  exactly like a unicast probe (its UDP socket receives it the same
  way), and the response is validated exactly per §6.2.
- Every state, timeout, and transition in §6.4 is **identical**
  whether or not that broadcast probe is sent and whether or not it is
  answered. It can only ever shorten a sweep that was already going to
  succeed or fail on unicast. An implementation that omits it entirely
  is fully conforming.

### 6.6 Discovery timing summary

| Parameter | Value |
|---|---|
| Probe retries to last-known (interval) | 3 probes at 0 / 300 / 600 ms |
| `TRY_LAST_KNOWN` total window | 1000 ms |
| Sweep probe rate | 64 / s (≈ 4 s per /24) |
| Sweep listen tail after last probe | 1500 ms |
| Sweep rounds before manual | 2 |
| TCP connect timeout | 1500 ms |
| First-header wait after connect | 2000 ms |
| Console probe response rate limit | 1 per source IP per 50 ms |

Worst case, cold start, console on a new IP: ~1 s (last-known miss) +
~11 s (two sweep rounds) → manual entry offered at ~12 s, with the
console typically found in the first sweep round at ~≤ 5.5 s.

---

## 7. Configuration interactions

- `config.txt` (DESIGN §0.4) may set the **TCP data port**. Default
  39733. If changed, discovery advertises the actual port (§6.1) and
  the automated flow is unaffected. The **UDP discovery port 39734 is
  fixed** and not configurable — a movable discovery port would defeat
  discovery. Manual entry assumes the default data port (§6.4.6).
- Config fps/quality caps filter the ladder (§5.2). Config screen
  selection can disable a screen entirely; a disabled screen sends no
  frames and consumes no counter values. A viewer MUST tolerate the
  indefinite absence of either screen (Phase 1 is top-only by design
  and is fully conforming — absence of a screen is never an error).
- Config is read at module start. Changing it requires a module
  restart (in practice, a reboot); the protocol has no live
  reconfiguration message, by design (§1.3).

---

## 8. Logging and self-test obligations (protocol-visible parts)

Per DESIGN §8.3, the module testifies about itself. The protocol
surface of that obligation:

- The console's SD-card log records, at minimum: listener up (data
  port, discovery port), each probe response sent (source IP), each
  data connection (peer IP), each governor rung change with its
  trigger class (§5.3), abort and queue-drop counts per second, and
  each disconnect with its reason. A hardware run that produces no
  picture must still produce a log that says which link broke.
- The viewer exposes, at minimum: current state (§6.4), connected
  console IP/port, per-screen received fps, bytes/second, drop count
  (counter gaps), corrupt count (CRC/decode failures). These are the
  numbers every test report quotes.

---

## 9. Conformance checklist

A console implementation conforms iff: it listens per §1.1/§6.1;
emits only §2 packets with §4 JPEG parameters; slices per §3 with no
allocation outside the §3.3 table; governs per §5 (ladder, triggers,
hysteresis, pacing, start rung); answers probes per §6.1; and treats
config per §7.

A viewer implementation conforms iff: it validates per §2.6 (including
the close-on-desync rule); computes drops per §2.5; implements the
§6.4 state machine with §6.6 timings; keeps manual entry available in
every state; persists last-known only per §6.4.4; and depends on
broadcast for nothing (§6.5).

---

## 10. Coordinator-pin review

The coordinator pin (TCP 39733 data; UDP 39734 discovery; probe
`"WCFP?"` + 4-byte nonce; response `"WCFP!"` + nonce echo + 2-byte LE
TCP port + 1-byte version; broadcast optional-extra only) was
implemented as specified. **No defect in the pin was found.** Two
underspecifications in the pin — not defects, since both resolve
without changing any pinned byte — are closed by this document:

1. The pin does not state the nonce's byte order. §6.1 makes the nonce
   opaque with verbatim echo, so byte order cannot cause an
   interop failure; §6.3 pins the viewer's internal choice (LE) for
   log consistency.
2. The pin does not state where the response is addressed. §6.1 pins
   unicast to the probe's source IP **and source port** (a viewer
   probing from an ephemeral port must get its reply there, not on
   39734).

One interaction worth the coordinator's attention (a consequence, not
a defect): because the response carries the *actual* TCP port, a
console reconfigured away from 39733 remains fully discoverable by the
automated stack, but §6.4.6 manual entry — which has no probe — cannot
reach it. That asymmetry is accepted and documented in §7 rather than
fixed by adding a probe to manual entry, because manual entry's value
is precisely that it works when every other assumption has failed.
