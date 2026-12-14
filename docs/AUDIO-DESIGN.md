# AUDIO-DESIGN.md — Audio Streaming to BUILDABLE Design (Shift 6, Lane S6-AUDIO)

**Status: DESIGN — complete to buildable depth, nothing implemented on
console, no protocol adopted.** This lane changes no code in any console
tree, edits neither `DESIGN.md` nor `PROTOCOL.md`, and builds no package.
Adopting §3 (the wire format) is a protocol-revision decision for Nate
(blocker B1, §8). Everything else in this document is written so that the
day a qualifying probe-yes lands (§9), the build steps there execute
without a further design round.

**Companion artifact:** `audio_proto.py` (this lane) — a PC-side,
stdlib-only prototype of the packet format, the codec, and the viewer
sync engine, selftested and run against the real simulator-v2 stream.
Measured results are quoted in §7 and labelled **[PROTO]**.

**Sources built on (read this shift, not from memory):**
`DESIGN.md` (§0, §4.1, §6 Phase 4, §9.3/§9.5/§9.8) ·
`lanes/design-protocol/PROTOCOL.md` (WCF2, pinned) + `DECISIONS.md`
(D21/D24 in particular) · `lanes/s2-audio/AUDIO-FEASIBILITY.md`
(FEASIBLE-WITH-CONDITIONS, conditions C1–C5) ·
`lanes/s2-audioprobe/AUDIO-PROBE.md` (Package #4 DSP step) ·
`lanes/s3-probe2/PROBE2-IMPL.md` (V7 = the Package #4 step folded in
unchanged) · `test-package-5/TEST-CARD-05.md` step 10 + `PACKAGE-5.md` ·
`lanes/s2-ladder-model/ladder_table.csv` (video bytes/s per rung) ·
`lanes/s4-polish/PROTOCOL-AMENDMENT-HALFRES.md` + its S5 implementation
note (half-res ladder exists behind a config switch, **not adopted**) ·
`module-stream/STREAM-IMPL.md` addenda (current module memory total).

**Labelling:** **[PROVEN]** = cited source or measured in this lane ·
**[DESIGN]** = a decision this document makes (buildable as written) ·
**[UNKNOWN]** = still a fact only hardware can give.

---

## 0. The one-paragraph design

Tap the DSP final mix read-only (the route the probe tests — §1), batch
10 DSP frames (≈48.9 ms) per packet, encode **IMA-ADPCM stereo at the
DSP's native rate** (32,768 B/s payload, 33,546 B/s on the wire
**[PROTO]**), and interleave the packets on the **existing** WCF2 TCP
connection as a third packet kind (`screen_id = 2`, per-packet
`version = 3`, same 32-byte header). The viewer decodes per-packet
(block-independent predictor state, so a lost packet is a ≤48.9 ms hole,
never stream corruption), concealment-fills counter gaps with exact
silence, and plays out on the shared `capture_tick_ms` timeline behind a
180 ms jitter buffer with measured-drift correction and drop/pad hard
resync. Audio is the governor's **first shed** — before any video rung
moves — and is **off at the floor rung** of whichever ladder variant is
active. Total cost: ≤49,664 B of the current 163,528 B headroom, ≤2% of
one core charged to the governor, zero new files on the SD card, zero
NAND anything, and — on the route the probe tests — **zero new service
grants** (§8, B2 is the one check that could change that).

---

## 1. The tap (what a probe-yes actually proves — and what it does not)

The tap design is unchanged from the feasibility lane and is **not**
re-decided here; this section pins which probe evidence this design is
allowed to consume.

- **[PROVEN]** The mix lives in two alternating 0x8000-byte DSP shared
  areas (physical 0x1FF50000 / 0x1FF70000); the output-samples structure
  is 640 B of stereo s16, 160 samples/channel, at area offset 0xA80; the
  frame counter is the area's last u16 (offset 0x7FFE)
  (AUDIO-FEASIBILITY §1.2/§8 S3–S4; AUDIO-PROBE §1).
- **[PROVEN]** The probe step that tests the read-only tap exists in two
  vehicles: the Package #4 sysmodule variant (superseded, DO-NOT-RUN
  package shape) and **step V7 of probe2**, shipped in Test Package #5
  as a Homebrew-Launcher **app** (PROBE2-IMPL §2 table; PACKAGE-5).
- **[PROVEN — and load-bearing]** Package #5's own card limits V7's
  weight: *"in this app vehicle its readings are opportunistic evidence
  only — not the audio verdict"*, and the card arranges **no sound**
  for the run (TEST-CARD-05 step 10). An app-vehicle process is not the
  sysmodule process: its mapping/permission surface differs, and with no
  sound arranged, the strongest verdict it can honestly return is
  counter-liveness, not mix-liveness.
- **[DESIGN] Qualifying-yes rule.** This design unlocks (§9) only on a
  **sysmodule-vehicle** DSP verdict of `C1-PASS-CANDIDATE` (AUDIO-PROBE
  §3: counter advancing over both the 50 ms and 60 s windows, output
  checksum changing, nonzero samples in the 60 s set) **with an
  identifiable sound verifiably playing** across the 60 s window **and**
  Nate's ears reporting no disturbance (AUDIO-PROBE §3, last row: an
  audible glitch is a FAIL regardless of log). A Package #5 V7 result —
  in either direction — is supporting evidence for planning that run,
  never a substitute for it. If the parent shift's "probe" turns out to
  mean only the Package #5 app run, treat the unlock as **not yet
  earned** and §9 step 1 is the next action, not step 3.
- **[DESIGN] Tap mechanics for the build** (from AUDIO-PROBE §1 +
  AUDIO-FEASIBILITY §6 F4): copy only the area the frame counter's
  parity says the DSP is **not** writing; `InvalidateProcessDataCache`
  before the copy; re-read the counter after the copy and discard the
  batch on mismatch; never write the region; one attempt per
  owner-change, logged, never a retry loop (F2/F3 discipline stands).
- **[DESIGN] Counter extension.** The on-DSP counter the probe reads is
  a u16. The module extends it to the u32 wire counter (§3) by unwrap:
  each new u16 reading is placed at the unique u32 value congruent to it
  mod 2¹⁶ nearest the previous extended value — the same wrapping
  arithmetic PROTOCOL §2.5 already pins for video. A discontinuity that
  cannot be an unwrap (owner change, F3) raises `AUDIO_RESET` (§3.3)
  instead of fabricating continuity.

---

## 2. Audio format — the decision and its reasoning

| Parameter | Pinned value | Why |
|---|---|---|
| Source | DSP final mix only (post-mix output samples) | The only system-wide source; CSND-only sound stays silent by scope (feasibility F8 — NTR-HR needed a second, experimental mechanism for CSND; not Phase 4) |
| Channels | **2 (stereo)**, L/R as mixed | The mix is stereo; a mono mixdown would discard the mix's own balance for a 16 KB/s saving the budget does not need (§6) |
| Native rate | **32,728 Hz nominal** — 160 samples ÷ ≈4.889 ms per DSP frame; frame cadence ≈204.55 frames/s **[PROVEN as ≈32.7 kHz / ≈204.6 fps: feasibility §1.2, AUDIO-PROBE §1]** | The DSP's own rate. Any other rate forces a resampler onto the console CPU for zero benefit; resampling belongs on the PC (§5.3), which has the cycles |
| Wire rate field | The nominal rate is carried in every packet (§3.2) but the viewer **must not trust it for timing** — it derives the true rate from (counter, tick) pairs (§5.2) | The exact Hz is a libctru formula (`SYSCLOCK_SOC/512`, feasibility S5), not a measured constant of Nate's console; the probe's 60 s counter/tick pair is the first measurement, and the viewer's estimator keeps measuring forever. A design that hard-codes the third decimal of a clock it has never measured is how silent drift bugs are born |
| Encoding (default) | **IMA-ADPCM, 4 bits/sample, per-channel independent streams** | See codec table below |
| Batch | **10 DSP frames = 1,600 samples/channel ≈ 48.9 ms per packet** | §3.1 arithmetic |
| Fallback codecs (config-selected only, never mid-stream) | `ulaw` (codec 1), `pcm16` (codec 2, diagnostic) | §2.1 |

### 2.1 Codec choice — why ADPCM, why not the others

| Codec | Bytes/s (payload) | Console CPU | Quality | Verdict |
|---|---|---|---|---|
| **IMA-ADPCM stereo** | **32,768** | ~1.3 Mcycles/s arithmetic bound, <0.5% of one core (feasibility §4.2) | ~30 dB-class SNR; prototype tone round-trip max error 130/32768 after settle **[PROTO]** | **DEFAULT.** 4× under PCM, no resampler, trivial decode both sides |
| µ-law stereo | 65,536 | negligible | Better on quiet material, worse than ADPCM on loud/complex; companding artefacts differ, not strictly better | **Reserved (codec 1)** — the A/B alternative if Nate's ears reject ADPCM on music (feasibility §4.1: that judgement is a listening decision for Nate, blocker B4) |
| Raw PCM16 stereo | 131,072 | ~0 (memcpy) | Perfect | **Reserved (codec 2), diagnostic only** — at R5-class video rates it would be the largest stream component (feasibility §4.1); permitted only via config for short quality-reference captures, and the governor treats codec 2 as audio-ineligible above the floor-plus-one rung (§6.3) |
| Opus / AAC / MP3 | — | "High" class; no plausible path under the shared 25%-of-one-core ceiling (feasibility §4.2) | — | **Excluded**, as the feasibility lane already ruled |

**[DESIGN] Block independence is part of the codec choice, not a
detail.** Each packet carries, per channel, a 4-byte block header
(s16 predictor = 0, u8 step index = 0, u8 reserved = 0) and encodes its
1,600 samples starting from that reset state (the prototype implements
exactly this). Cost: the first few samples of each packet encode from a
zero predictor — measured max error after a 200-sample settle is 130 on
a full-scale-class tone **[PROTO]**, and the reset transient is inside
one 48.9 ms packet. Benefit: ADPCM predictor state never crosses a
packet boundary, so a dropped or CRC-failed packet corrupts **nothing**
beyond itself — the property the whole loss story (§5.4) rests on.

---

## 3. Packetisation — WCF audio packets (proposed protocol revision)

**This section is a proposal for a PROTOCOL.md revision (blocker B1).
PROTOCOL.md as pinned cannot carry audio** — its §2.6 validators reject
`screen_id ∉ {0,1}` by closing the connection (feasibility §5). Nothing
here is adopted until Nate decides; §3 is written to be pasted into a
revision verbatim.

### 3.1 Shape

- **Same connection, same send ring, same 32-byte header.** One TCP
  connection (39733), audio packets interleaved with video packets in
  send order. No second port, no second socket, no upstream message
  (DECISIONS D21 stands: the viewer still sends nothing; audio is
  enabled console-side by `config.txt`, §3.5).
- **Batch arithmetic [PROVEN inputs]:** 10 DSP frames × 640 B = 6,400 B
  PCM in → per channel 4 B header + 800 B nibbles = 804 B → **payload
  1,608 B**, packet **1,640 B**, ≈20.45 packets/s → **33,546 B/s on the
  wire [PROTO — measured from the prototype's encoder output]**.
- Packets are emitted on the DSP frame cadence as batches complete —
  never bursty, never caught up after a stall (the pacing rule of
  PROTOCOL §5.4 applied to audio: missed batches are counter gaps,
  not a burst).

### 3.2 Header — field by field (offsets are PROTOCOL §2.3's)

| Offset | Field | Audio-packet value / meaning |
|---|---|---|
| 0 | `magic` | `"WCF2"` — unchanged. The family magic; discrimination is by `version` + `screen_id`, exactly as WCF1-vs-WCF2 discrimination already works by magic (PROTOCOL §2.10) |
| 4 | `version` | **3** — on audio packets only. Video packets in the same session keep `version = 2` byte-for-byte. An updated viewer accepts {2 = video, 3 = audio} per packet; a WCF2-only viewer fails cleanly (close + rediscover) on the first audio packet — the same diagnosable failure class the half-res amendment already accepted (HALFRES §4). Consoles send audio packets **only** when `audio=on` in config (default **off**, §3.5), so no existing deployment changes behaviour |
| 5 | `header_len` | 32 |
| 6 | `screen_id` | **2 = audio**. (0/1 remain top/bottom.) |
| 7 | `flags` | §3.3 |
| 8 | `frame_counter` (u32) | **Extended DSP frame counter (§1) of the first DSP frame in this packet.** Consecutive packets differ by exactly 10 when nothing was lost. Gap arithmetic is PROTOCOL §2.5's, with the gap unit = DSP frames (≈4.889 ms each): `gap_frames × 160` = concealed samples per channel |
| 12 | `slice_index` | 0, always (validated as in §2.6) |
| 13 | `slice_count` | **10** — DSP frames per packet. Informational, as pinned |
| 14 | `quality` byte → **`audio_codec`** | 0 = IMA-ADPCM stereo · 1 = µ-law stereo · 2 = PCM16 stereo. No other value is ever sent; a receiver rejects others as a header failure |
| 15 | `colour_format` byte → **`audio_channels`** | **2**. No other value is ever sent in this revision |
| 16 | `width` (u16) → **`sample_rate_nominal`** | 32728 (nominal; §2's caveat applies — display/validation only, never timing) |
| 18 | `height` (u16) → **`samples_per_channel`** | 1600 |
| 20 | `payload_len` | ADPCM: **1608** · µ-law: 3200 · PCM16: 6400. (All far inside the 163,840 ceiling; the ceiling does not move) |
| 24 | `capture_tick_ms` | Console monotonic tick at the tap of this batch's **first** DSP frame — the same clock, same semantics, same wrap rule as video (PROTOCOL §2.3). This field is the entire A/V sync mechanism (§5) |
| 28 | `payload_crc32` | CRC-32 over the payload only, PROTOCOL §2.7 parameters unchanged |

Payload layout (ADPCM): `[L block: 4 B header + 800 B nibbles]
[R block: 4 B header + 800 B nibbles]` — channel blocks, not
sample-interleaving, because the channels' predictor states are
independent. (µ-law: sample-interleaved L/R bytes, no block headers.
PCM16: sample-interleaved s16 LE, no block headers. Both are
config-only codecs; their layouts are pinned here so the revision is
complete, but only ADPCM is in the first build — §9 step 5.)

### 3.3 Flags (audio packets)

| Bit | Name | Meaning |
|---|---|---|
| 0 | `DROP_BEFORE` | ≥1 DSP frame was consumed by the tap but never sent since the last audio packet sent (ring drop / abort). Redundant with the counter gap; set anyway, per the video rule's own reasoning |
| 1 | `CONFIG_CHANGED` | First audio packet of the connection, and first after any of {codec change, owner change, tap re-acquisition} |
| 2 | `STREAM_END` | As pinned — session-level; sent on a video packet as today. An audio packet never carries it in this revision |
| 3 | — | Reserved for audio (bit 3 is `RES_HALF` on video packets under the unadopted half-res amendment; on audio packets it MUST be sent 0 and ignored) |
| 4 | `AUDIO_RESET` | Predictor/counter discontinuity at the source: owner change (F3), tap re-acquisition, or a counter unwrap failure. The viewer flushes its audio buffer and re-anchors on this packet (§5.4). Always accompanied by `CONFIG_CHANGED` |
| 5–7 | — | Reserved. Send 0, ignore on receipt |

### 3.4 Receiver validation (delta on PROTOCOL §2.6)

For a packet with `screen_id == 2`: check magic; `version == 3`;
`header_len == 32`; `slice_index == 0`; `audio_codec ∈ {0,1,2}`;
`audio_channels == 2`; `sample_rate_nominal == 32728`;
`samples_per_channel == 1600`; `payload_len` == the codec's pinned
length. Failure of any header rule = the pinned consequence (close +
rediscover — framing cannot be trusted). CRC failure = drop this
packet only, count it, conceal by counter gap at the next good packet
(§5.4) — framing is intact because `payload_len` was honoured, exactly
the pinned CRC asymmetry. A viewer that does not implement audio MUST
NOT receive any: audio flows only under console config (§3.5), and
enabling it is an explicit act that pairs with an updated viewer —
stated here so adoption is eyes-open, as HALFRES §4 stated its edge.

### 3.5 Config (console side, the only control surface)

New keys in the existing `/3ds-capture/config.txt` (no new file —
DESIGN §0.4's list is unchanged):

| Key | Values | Default | Effect |
|---|---|---|---|
| `audio` | `on` / `off` | **off** | Master switch. Off = no tap attempts, no audio packets, zero audio CPU — byte-identical behaviour to today's module |
| `audio_codec` | `adpcm` / `ulaw` / `pcm16` | `adpcm` | Codec for the session; read at module start like all config (PROTOCOL §7: no live reconfiguration) |

Viewer-side there is no request channel and none is added; a viewer
that wants silence uses its own mute (§5.5), and the 33 KB/s a muted
viewer still receives is the accepted F7 waste from the feasibility
lane.

### 3.6 Logging (protocol-visible, per PROTOCOL §8's pattern)

The console log gains: tap acquisition result + result code (once per
owner-change), audio packets sent / ring-dropped / aborted per second
alongside the existing abort/drop counts, codec, and every
`AUDIO_RESET` with its cause token. The viewer exposes: audio state
(§5.5), buffer ms, measured rate ratio (ppm), skew ms, gaps concealed,
CRC drops, resyncs. A hardware run that produces no sound must still
produce a log that says which link broke — DESIGN §8.3's rule, applied.

---

## 4. Console-side pipeline (build shape, not code)

Four stages, all inside the existing module, all funded in §6.2:

1. **Tap** (on the capture/encode thread's schedule — **no new thread**
   in the first build; the tap+encode quantum is ~50 µs-class per batch
   and rides the existing pacing loop; if measurement on hardware says
   otherwise, the 8,192 B thread stack in the §6.2 table is the
   pre-funded fallback): every DSP frame boundary is far too frequent
   to poll (204.55/s), so the tap polls the frame counter at the
   video pacing loop's cadence and copies any complete inactive-area
   frames it has not yet taken — worst case it takes several frames
   per poll; the double-area geometry (each area holds one frame's
   output structure, alternating) means the poll cadence must stay
   well under one frame period per area-pair cycle… **[DESIGN
   correction, stated plainly]:** each shared area's output structure
   is overwritten every *other* frame (≈9.78 ms per area). A poll
   slower than that loses frames *at the tap* — visible as counter
   gaps the viewer conceals, but a poll at video-frame cadence
   (33–100 ms) would lose most of the mix. **The tap therefore runs
   its own 4 ms timer poll** (250/s; each poll is a counter read +
   at most one 640 B copy — memcpy-class, feasibility §4.2). This is
   the one genuinely new scheduling obligation audio adds, and it is
   why the CPU cap in §6.1 is a *measured* cap with an off-switch, not
   an assumption: if the 4 ms poll + copy + encode measures above cap
   on hardware, audio sheds and stays off (F5) rather than degrading
   the module.
2. **Batch**: accumulate 10 frames per channel into the batch staging
   (§6.2); on owner-change/counter-discontinuity mid-batch, discard
   the partial batch and set `AUDIO_RESET` on the next packet (F3).
3. **Encode**: ADPCM per §2.1 from reset state per packet.
4. **Enqueue**: into the **existing** 256 KiB send ring at **lowest
   priority** — audio enqueue is best-effort-only: if the packet does
   not fit whole, it is dropped and `DROP_BEFORE` is set on the next
   audio packet (feasibility F6). Video's atomic-enqueue rule is
   untouched and video is never refused in audio's favour.

Failure posture is the feasibility lane's table (F1–F10), adopted
unchanged: silent-absent when no owner exists (F1), permanent-off-for-
session + one log line if the tap is denied in the field (F2), audio
failure is **never** a reason for the module to go INERT.

---

## 5. Viewer playback path and sync

### 5.1 The timeline (one clock, already on the wire)

Both media already share the only clock that matters:
`capture_tick_ms`, the console's monotonic ms at capture-begin
(PROTOCOL §2.3/§2.5). No new clock, no NTP, no wall time. The viewer
anchors its local monotonic clock to the tick on the first packet of
either kind (`anchor = (tick, local_ms)`, wrapping subtraction per
§2.5) and schedules **everything** — video display and audio playout —
at `tick + delay` on that anchored timeline. Video's delay is its
existing display-on-receipt behaviour in practice; audio's delay is
the jitter buffer below. Sync is therefore a *comparison*, not a
negotiation: at any moment, the audio playhead's tick position and
the displayed video frame's tick are both known, and their difference
is the skew.

### 5.2 Drift — measured, corrected in ratio, never in jumps

Two oscillators are involved (the DSP frame cadence and the tick's
timebase — feasibility §4.4's **[UNKNOWN]**, which probe step 5
measures once and the viewer measures continuously):

- The viewer keeps the last ~600 (counter, tick) pairs and estimates
  the true sample rate by endpoints regression:
  `measured = Δcounter × 160 / Δtick_seconds`. **[PROTO]** the
  prototype's estimator recovered an injected **+300 ppm** drift to
  within 0.0002 of the true ratio (reported 1.000300) and sat at
  0.999993–1.000011 on undrifted runs.
- Correction is applied **only** as the resample ratio (§5.3), clamped
  to **±0.5%** — far above any plausible crystal disagreement
  (300 ppm = 0.03%), far below audibility as a pitch shift.
- Uncorrected, 300 ppm drift accumulates 300 µs of skew per second —
  40 ms in ~2.2 minutes. That is the honest scale of the problem:
  drift correction is not optional polish, and a viewer that plays
  audio at the nominal rate against tick-timed video **will**
  visibly desync inside one song. The estimator is therefore part of
  the conformance surface, not an enhancement.

### 5.3 Playback chain (per viewer)

```
packet → CRC check → ADPCM decode (per-channel blocks, reset state)
       → PCM16 stereo @ native rate → ratio resample (linear, ratio =
         device_rate / measured_rate) → device queue
```

- **Decode**: IMA-ADPCM decode is the encode's mirror (table class,
  feasibility §4.2); in the stdlib-only Witness tab it is a pure-Python
  loop over 65,536 samples/s — single-digit ms of CPU per second of
  audio, two orders under the tab's JPEG decode cost. The prototype's
  decoder is the reference implementation **[PROTO]**.
- **Resample**: native (~32.7 kHz) → the output device's rate
  (48,000 Hz typical). **Linear interpolation is the pinned floor** —
  at these rates and for game audio it is adequate, it is ~20 lines,
  and it absorbs the §5.2 drift ratio for free (one resampler, two
  jobs). A viewer MAY substitute a better filter; it MUST apply the
  measured ratio.
- **Output device**: on Nate's Windows PC, **waveOut via ctypes/winmm**
  — ctypes is stdlib, so the project's Python-stdlib-only rule
  (DESIGN §8) survives intact; no pip, no external player. Buffering:
  4 × 100 ms waveOut buffers fed from the jitter buffer. On a machine
  with no audio device (or a non-Windows host), the chain runs
  identically and discards at the device stage, UI showing
  "audio: no device" — playback failure never blocks, delays, or
  sheds video.
- **Threading**: decode + device feed run on the viewer's audio
  thread, fed by a bounded queue from the receive path. The receive
  path never waits on audio; a full audio queue drops the *newest
  audio packet* and counts it (the viewer's mirror of the console's
  ring rule).

### 5.4 Skew policy — what the viewer does, exactly

| Condition | Action |
|---|---|
| Packet arrives with counter gap | Insert **exactly** `gap_frames × 160` samples of silence per channel at the gap position (concealment). **[PROTO]** lossy run (every 17th packet dropped): 36 gaps concealed, 57,600 samples inserted, stream continued |
| CRC-failed packet | Same as a gap (its counter value is known from the header; the next good packet's gap covers it) |
| `AUDIO_RESET` packet | Flush the jitter buffer, re-anchor the sample timeline on this packet, resume at target delay. One audible click/silence ≤ buffer depth is acceptable; a torn stream is not |
| \|skew\| ≤ 40 ms | Nothing. Inside lip-sync tolerance; chasing it causes pumping |
| \|skew\| > 40 ms sustained 2 s | **Hard resync on audio only**: drop buffered audio (if late) or insert silence (if early) to re-centre on the video tick; count one resync; log it. Video is never dropped, repeated, or retimed for audio |
| Buffer underrun (< 80 ms buffered) | Output silence; enter rebuffering until 180 ms is buffered, then resume (hysteresis prevents flutter at the edge) |
| Buffer overrun (> 400 ms) | Drop oldest whole packets until at target — a stalled-then-recovered network must not leave the stream seconds behind live (the audio mirror of PROTOCOL §5.4's send-side rule) |
| No audio packets (owner absent, F1 / audio off / pre-audio console) | UI state "no audio source"; video path untouched |

**Jitter buffer: 180 ms target, 80 ms low-water, 400 ms high-water.**
180 ms is chosen against the home-Wi-Fi reality the video side already
lives with (send timeout 250 ms, PROTOCOL §1.4): one Wi-Fi hiccup of
ordinary size is absorbed whole, and 180 ms of fixed A/V delay is
imperceptible for a spectator stream (this is a capture viewer, not a
rhythm game).

### 5.5 Viewer UI obligations

An audio state line beside the existing per-screen stats (PROTOCOL
§8): state ∈ {off, no source, buffering, playing, muted, no device},
codec + nominal rate, buffer ms, drift ppm, skew ms, gaps concealed,
resyncs — and a **mute** control that stops device output while
decoding continues (unmute is then sample-aligned, not a rebuffer).
As with half-res labelling (HALFRES §7.2), honesty is a conformance
property: a viewer that plays silence without saying why is
non-conforming.

---

## 6. Budget vs the ladder

### 6.1 The audio increment (constant across rungs — that is the point)

| Resource | Audio cost | Basis |
|---|---|---|
| Wire bandwidth | **33,546 B/s** (1,608 B payload + 32 B header, ×20.45/s) | **[PROTO]** measured |
| Console CPU | **cap 2% of one core**, charged into the governor's `cpu_frac` like video work | Arithmetic bound <0.5% (feasibility §4.2: tap copy + ADPCM at ~20 cycles/sample); the cap is 4× the bound and is a *measured* governor input — breach = audio sheds (F5), never an argument |
| Memory | **≤49,664 B** (table §6.2) | Feasibility §4.3 sizing, re-based on current headroom below |
| Send ring | Shares the existing 256 KiB ring; worst-case occupancy at target delay ≈ 33.5 KB/s × 0.25 s send timeout ≈ 8.4 KB — ~3% of the ring | PROTOCOL §3.3/§1.4 arithmetic |
| Threads | 0 new (pre-funded +8,192 B stack if hardware measurement demands one) | §4 stage 1 |

### 6.2 Memory funding (DESIGN §9.3 rule: funded by name, from headroom)

Current module total is **1,409,336 B of the 1,572,864 B ceiling —
headroom 163,528 B** **[PROVEN: STREAM-IMPL S4-MOD2 addendum]**
(superseding the feasibility lane's 191,968 B figure, which predates
the shutdown-watch thread).

| Audio allocation | Bytes |
|---|---|
| Tap double-buffer (inactive-area copy) | 1,280 |
| Batch staging (10 frames PCM in / ADPCM out) | 8,000 |
| Audio packet staging (one whole packet) | 1,640 |
| ADPCM state + tables | 1,024 |
| Audio jitter staging on console side (ring bookkeeping) | 28,528 |
| Audio thread stack (pre-funded, §4) | 8,192 |
| Counters / state / misc | 1,000 |
| **Total** | **49,664** |
| **Headroom after audio** | **113,864 B (7.2% of ceiling) — still unspent** |

The mapping-cost question from feasibility §4.3 (does mapping the two
32 KiB areas consume budget?) is retired by the probe's own pool check
(AUDIO-PROBE §1 step 7: `mapping_cost_bytes=0` on the identity-query
route). Even under the worst reading (65,536 B charged), audio totals
115,200 B < 163,528 B — it fits either way, and §9 step 5's funding
entry in DESIGN §9 records which reading hardware gave.

### 6.3 Per-rung table — pinned ladder (the adopted ladder)

Video bytes/s are the ladder model's central 4:2:0 estimates
**[PROVEN: ladder_table.csv]**; CPU verdicts are the model's. Audio's
CPU is inside the governor cap at every rung — the binding question
per rung is policy (does this rung deserve audio?), answered by the
shed rule in the last column.

| Rung | Video | Video B/s | + Audio B/s | Total B/s | Audio Δ | Audio state |
|---|---|---|---|---|---|---|
| R0 30fps q80, bot 10 | ceiling | 539,570 | 33,546 | 573,116 | +6.2% | **ON** |
| R1 30/70, bot 5 | | 383,450 | 33,546 | 416,996 | +8.7% | **ON** |
| R2 20/70, bot 5 (start) | | 270,680 | 33,546 | 304,226 | +12.4% | **ON** (from session start) |
| R3 20/55, bot 2 | | 183,243 | 33,546 | 216,789 | +18.3% | **ON** |
| R4 15/55, bot off | | 127,243 | 33,546 | 160,789 | +26.4% | **ON** — last rung with audio |
| R5 10/40, bot off (floor) | | 63,831 | — | 63,831 | — | **OFF** |

Rules that produce the last column (all **[DESIGN]**, all governor-side):

1. **Audio sheds first.** On *any* governor step-down trigger
   (PROTOCOL §5.3, hard or soft), audio turns off **before** the rung
   moves. Only if a trigger fires while audio is already off does the
   rung itself step down. Audio is cheaper to lose than any video
   dimension and restores cheaper — this is feasibility C4, mechanised.
2. **Floor = silent.** At the floor rung audio is off regardless of
   triggers: the floor means the console is at minimum service, and a
   stretch feature does not ride the lifeboat.
3. **Restore hysteresis.** Audio restores only after **10 consecutive
   clean seconds at a non-floor rung** (mirroring §5.3 step-up) **and**
   expiry of any post-step-down dwell. Audio cannot flap.
4. **Codec 2 (PCM16) exception:** with `audio_codec=pcm16`, audio is
   eligible only at R0–R2 (its 131 KB/s would exceed R4's entire video
   rate); at R3/R4 the governor holds audio off and the log says why.
5. **Wi-Fi never binds.** Worst total (R0 + audio, 573 KB/s) is ~57%
   of the *floor* of the realistic throughput range (1–2.5 MB/s,
   DESIGN §3.2). Bandwidth is not the reason audio ever sheds; CPU
   discipline and ring priority are.

### 6.4 Per-rung table — half-res variant (only if Nate adopts it)

The half-res ladder (R5′ 20/70 bot 5 · R6′ 20/55 bot off · R7′ 10/40
bot off, half-res) is **implemented behind `ladder_variant` config,
default `pinned`, and NOT adopted** (HALFRES status + S5 note). If it
is ever adopted, the same three rules apply mechanically: audio **ON**
at R5′ (video 83,000 B/s → total 116,546, +40.4%) and R6′ (69,000 →
102,546, +48.6%), **OFF at R7′** (the variant's floor). No new design
is needed for the variant — the floor rule is variant-agnostic by
construction. **[PROVEN video figures: HALFRES §3.]**

### 6.5 What sheds first — the full order, one place

`audio → bottom-screen rate → JPEG quality → frame rate →
resolution (half-res variants only) → floor (video-only, audio already
gone)`. The first entry is this design's only change to the pinned
order, and it is an insertion at the top, not a rearrangement.

---

## 7. Prototype — what was actually built and measured (PC-side)

`audio_proto.py` (this lane, stdlib only, ~450 lines):

- **Implements:** the §3 packet pack/parse with CRC validation; the
  §2.1 block-independent IMA-ADPCM codec (encode + decode); a synthetic
  console tap on the true DSP cadence with injectable drift and ring
  drops; the §5 viewer sync engine (anchor, gap concealment, drift
  estimator, buffer discipline, hard resync).
- **Selftest results (2026-12-13, this machine) — `SELFTEST PASS`:**
  - Codec round-trip: wire packet exactly **1,640 B** → **33,546 B/s**;
    ADPCM max error after settle **130** (on a ±10,000-amplitude tone).
  - CRC corruption: detected, counted, packet dropped, framing intact.
  - Clean 30 s run: 613 packets, 0 concealed, 0 resyncs.
  - Lossy run (every 17th packet dropped): 36 gaps concealed, 57,600
    silence samples inserted at exact positions, stream continued.
  - Drift run (+300 ppm injected): estimator reported ratio **1.000300**
    (true: 1.0003); undrifted runs reported 0.999993–1.000011.
- **Against the real simulator:** `--sim` connected to a live
  `console_simulator2.py` (simulator-v2) and paired synthetic audio
  with **251 real WCF2 video frames** off the wire; the rate estimator
  converged to 1.000016–1.000132 against the simulator's real tick
  stream. (Sim mode does not drain playout — buffer growth there is a
  harness artefact, stated so nobody misreads it; buffer discipline is
  exercised in the selftest scenarios.)
- **What the prototype does not prove:** anything console-side (tap
  cost on ARM11, poll cadence under a real game, pool behaviour), the
  waveOut device stage (no audio device in this environment — the
  chain is built to the queue boundary), and ADPCM's quality on real
  game *music* (a tone is the easy case; B4 exists precisely because
  of this).

---

## 8. §0 compliance and blockers

### 8.1 §0 audit of this design

- **SD-only / no NAND:** audio adds **no file** to DESIGN §0.4's list.
  Config keys ride the existing `config.txt`; log lines ride the
  existing `capture.log`. Removal (§0.5) is unchanged and still
  complete. No CIA, no install, no FIRM, nothing ctrnand.
- **No rejected shapes:** the design uses none of §0.2's list and none
  of feasibility §2.4's audio rejections (no DSP ownership, no pipe
  consumption, no hooking/patching, no firmware swap).
- **Red XL:** untouched; audio inherits the §6.3 graduation gate
  whole — it is a module feature, and the module graduates or doesn't.
- **Dev unit only** for every §9 step that touches hardware.

### 8.2 Grant analysis — the constraint the task named

The design requires **no new service grant** on the route the probe
tests: the tap is `svcQueryMemory` + cache-invalidate + `memcpy` reads
— SVCs, not services — and the probe step ran with **zero grants added**
to a grant set of `srv:`, `gsp::Gpu`, `fs:USER`, `soc:U`, FS `0x8080`
SDMC-only **[PROVEN: AUDIO-PROBE §2]**. No `dsp::DSP`, no `csnd:SND`,
no ndsp symbols anywhere in the build (§9 step 5's audit greps for
exactly this). Two honest qualifications:

- The **streaming** module's grant set is `srv:`, `fs:USER`, `soc:U`
  (no `gsp::Gpu`) **[PROVEN: DESIGN §9.5]** — the tap needs nothing
  from `gsp::Gpu`, so this is not a gap.
- **SVC capability list** is the one unverified surface: the probe's
  exheader already lists `InvalidateProcessDataCache` (AUDIO-PROBE
  §1); whether the *streaming module's* kernel-capability list
  includes `svcQueryMemory` and `svcInvalidateProcessDataCache` has
  not been verified from its binary in any lane record this design
  read. That is blocker **B2** — a build-step check (§9 step 2), and
  **if the check fails, adding an SVC capability is an exheader change
  that goes to Nate as a C2-class decision before any build** — it is
  not assumed, not smuggled, and this design does not proceed past it
  silently.

### 8.3 Blocker list (everything that is not this design's to decide)

| # | Blocker | Owner | Blocks |
|---|---|---|---|
| **B1** | **Protocol revision decision** — adopt §3 as a PROTOCOL.md revision (new §11 + DECISIONS entry; version-3 audio packets exist only under it) | Nate | §9 steps 3+ |
| **B2** | **SVC-capability check** on the streaming module's exheader (`svcQueryMemory`, `svcInvalidateProcessDataCache`). If absent → exheader change = C2-class grant decision | Check: build lane · Decision if needed: Nate | §9 step 5 |
| **B3** | **Qualifying probe-yes** per §1's rule (sysmodule vehicle + sound playing + ears verdict). Package #5's app-vehicle V7 cannot supply it | Nate (hardware run) | §9, all steps |
| **B4** | **Codec listening decision** — ADPCM (default) vs µ-law on real game music; PCM16 stays diagnostic either way | Nate (ears) | Final codec default only; the build ships all three ids reserved, ADPCM implemented first |
| **B5** | **Half-res ladder Q1** (still open from HALFRES §9) — does *not* block audio: §6.4 covers both variants mechanically | Nate | Nothing in this lane |
| **B6** | **Witness-tab half-res desync** (S5-LADDER-SIM-VIEWER §5 observation: `wcapture.py` still rejects half-res frames) — a pre-existing viewer gap audio would inherit if both features ship together; the audio revision's viewer work (§9 step 7) must land in a viewer that also accepts the ladder variant in use | Viewer lane | Joint ship only |

No other blockers. In particular: **no NAND question exists anywhere
in this design**, and no step in §9 touches NAND, installs anything,
or modifies a stock component.

---

## 9. What a probe-yes unlocks — the build steps, in order

Precondition: the §1 qualifying yes (B3 satisfied) is in hand, as a log
returning `DSP VERDICT tap=READABLE branch=C1-PASS-CANDIDATE` from the
sysmodule vehicle with the sound-on/ears conditions met.

1. **Record the verdict.** DESIGN §9 addendum: the C1 branch, the
   probe's 60 s (counter, tick) drift pair (the first real drift
   number — check it against §5.2's estimator range), the pool result
   with areas mapped (settles §6.2's funding reading), and Nate's ears
   verdict. If the drift pair shows >±0.5% disagreement, stop: §5.2's
   clamp is wrong for this hardware and the sync design reopens
   before any build.
2. **SVC check (B2).** Dump the current streaming CXI's exheader
   kernel caps; confirm `svcQueryMemory` +
   `svcInvalidateProcessDataCache` are present. Present → proceed.
   Absent → stop and take the exheader change to Nate (C2-class).
3. **Protocol adoption (B1).** On Nate's yes: PROTOCOL.md gains §11
   (this document's §3 verbatim), DECISIONS.md gains the entry
   (version-3 audio packet kind; rejected alternatives: second
   channel, in-band WCF2 smuggling, upstream request channel), and
   `reference_parser.py` + the fuzz harness learn the audio packet
   kind *first* — spec executables before implementations, per
   project practice.
4. **Simulator + viewer, PC-side.** Simulator-v2 gains a synthetic
   audio source (tone at the true cadence, drift/drop injectable —
   the prototype's `SyntheticTap` is the reference); `audio_proto.py`'s
   sync engine is promoted into the standalone viewer and its
   selftest scenarios become regression tests (clean / lossy / drift /
   reset). Gate: viewer plays simulator audio in sync with simulator
   video for a 10-minute soak with 0 unexplained resyncs.
5. **Console build.** In `module-stream`, behind `audio=off` default:
   tap (§4 stage 1, 4 ms poll), batch, ADPCM encode, lowest-priority
   ring enqueue, governor audio-first shed (§6.3 rules), §3.6 log
   lines. §0 audit round on the diff *before* any package: symbol/
   string scan proves no dsp/csnd/ndsp reference; memory funding entry
   (49,664 B, §6.2) written into DESIGN §9 in the same change.
   Measured on the bench: audio CPU share into the governor's
   accounting, verified ≤2% cap with a real title running (spike
   vehicle first if the module run is not yet callable).
6. **Host tests.** ADPCM vectors (prototype outputs as golden files),
   packet parser differential + fuzz (audio kind added to the existing
   harnesses), governor host suite extended with the §6.3 shed/restore
   cases incl. oscillation-unreachability for the audio restore path.
7. **Witness tab.** Audio chain (§5.3) + state line (§5.5) in the
   Capture tab — in the same viewer pass that closes B6 if the
   half-res variant is in play. Standalone viewer first if the tab
   lags; the tab is the endgame surface (DESIGN §3.3).
8. **Hardware package.** Next test package, **dev unit only**: card
   arranges an identifiable continuous sound (the Package #4 card's
   sound steps are the template), asks for the log **and** the ears
   verdict (sync feel, ADPCM quality — feeding B4), red XL excluded by
   name as always. Audio ships in the module only after this package's
   verdict; the graduation gate (§6.3 of DESIGN) is unchanged and
   still Nate's call.

**What a probe-yes does *not* unlock:** any grant beyond B2's check,
any protocol change beyond B1's adoption, CSND capture, or the red XL.
If the probe returns anything other than the qualifying yes, the
feasibility lane's branches govern (AUDIO-PROBE §3): COUNTER-ONLY /
UNPROVEN-STATIC → C1 fails in its simple form and a `dsp::DSP`-grant
probe variant needs Nate's explicit C2 decision before it is even
built; DENIED → audio is not feasible for this shape under §0 and
Phase 4 closes with that verdict recorded.

---

*End of design. Lane record: `AUDIO-DESIGN.md` + `audio_proto.py`
(SELFTEST PASS; sim-pairing run 251 frames) in
`~/workspace/3ds-capture/lanes/s6-audio/`. No console code written, no
protocol changed, nothing packaged, nothing run on a console.*

---

> **Correction — 2026-12-13 (Shift 7, Lane D refresh; factual only, no
> protocol adopted, no default changed):** two blocker entries in §8
> have moved since this design was written, both verified 2026-12-13:
>
> 1. **B2 is no longer an unverified check — it is a decided-fact
>    decision.** Lane S6-SVCCHECK (`lanes/s6-svccheck/SVCCHECK.md`)
>    dumped the audited streaming CXI (`b3255011…`, hash re-verified
>    2026-12-13 in both its preserved copies): `svcQueryMemory`
>    (0x02) is **PRESENT**, `svcInvalidateProcessDataCache` (0x55) is
>    **ABSENT** (no group-3 syscall descriptor; `stream.rsf` lists
>    `QueryMemory: 2` and no invalidate entry). Per §8.2's own rule,
>    §9 step 2 therefore does **not** pass: adding
>    `InvalidateProcessDataCache: 85` to the streaming module's
>    exheader is Nate's C2-class grant decision (the B2 packet),
>    required before any audio build. §8.2's "has not been verified"
>    wording and §9 step 2's "confirm … present" wording are stale
>    and should be read through this note.
> 2. **B6 is closed — its premise is stale.** Lane
>    S6-WITNESS-HALFRES found the Witness tab's half-res handling had
>    already landed in the tree in Shift 5 (F-HALF) after the stale
>    citation B6 was written from; it re-verified live half-res
>    streams on every decoder route with no desync, and the tab
>    selftest now stands at **218/218** (was 211/211). §8.3's B6 row
>    ("`wcapture.py` still rejects half-res frames") and §9 step 7's
>    "closes B6" framing should be read as already-satisfied; the
>    shipped Witness ZIP was **not** rebuilt (WITNESS-REZIP remains
>    blocked on Nate's explicit go-ahead).
>
> Everything else re-checked 2026-12-13 still stands: the §6.2 memory
> funding basis (module total 1,409,336 B, headroom 163,528 B —
> STREAM-IMPL records the Shift 6 log fix at accounting delta 0 B),
> and the §7 prototype numbers, re-run this shift: `audio_proto.py`
> selftest **PASS** — wire packet 1,640 B, 33,546 B/s, lossy run
> 36 gaps / 57,600 samples concealed, +300 ppm drift estimated at
> exactly 1.000300.
