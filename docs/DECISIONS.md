# WCF2 — Decision Log

Companion to `PROTOCOL.md` in this folder. Each entry: the decision
taken, the alternative rejected, and one line of why. The full
reasoning, where it is not one line, lives in the PROTOCOL.md section
cited. Decisions are numbered for cross-reference from PROTOCOL.md and
from future implementation briefs.

| # | Decision | Rejected alternative | Why (one line) |
|---|---|---|---|
| D1 | Payload is **one complete JPEG per frame**; slices exist only inside the encoder (PROTOCOL §2.1). | Per-slice independent JPEG strips, one packet per 32-line strip. | Strip JPEGs pay a full header + Huffman-table cost per strip, forbid entropy coding across strip boundaries, seam at every boundary, and force viewer reassembly state — all to save a staging buffer we have room for (§3.3). |
| D2 | Encoder buffers the finished JPEG in a fixed 160 KiB staging buffer; header is written only once `payload_len` is known (§2.2). | Stream the header first with a chunked/unknown length, or send slice packets as they encode. | A length-prefixed stream the viewer can frame without state beats saving one buffer; chunking reintroduces every partial-frame failure mode D1 removed. |
| D3 | Header is **32 bytes** with explicit fields for slice index/count, quality, colour format, tick, and payload CRC (§2.3). | Keep WCF1's 20-byte shape and add only a payload-length reinterpretation. | The extra 12 bytes cost ~0.4 KB/s at 30 fps and buy drop detection, per-frame quality truth, and corruption detection — the three things WCF1's header cannot express. |
| D4 | CRC-32 covers the **payload only**; header integrity is by sanity checks, and a bad header costs the connection (§2.6, §2.7). | A header CRC as well, enabling byte-scan resync after header corruption. | TCP header corruption in practice means desync, not a flipped bit; resync-by-scanning can lock onto JPEG bytes that look like a header, so honest close-and-rediscover beats clever resync. |
| D5 | `slice_index` is pinned to 0 and validated, rather than omitted from the header (§2.3). | A leaner header with no slice fields at all. | Keeping the field makes the layout a strict superset of a future sliced revision and forces any accidental sliced implementation to fail validation loudly instead of interoperating by luck. |
| D6 | Slice height is **32 lines** (§3.1). | 16 lines (finer yield granularity) or 48/60 lines (fewer yields). | 32 is the smallest slice that is a whole number (2) of 4:2:0 MCU rows while keeping the uninterruptible work quantum small; 16 splits the yield/MCU alignment at 4:2:0 and 48+ makes each quantum half again as rude to the game. |
| D7 | Chroma subsampling is **4:2:0** (§4). | 4:4:4 (no subsampling) for crisper coloured text, or 4:2:2 as a compromise. | Both screens' dimensions are exact multiples of 16, so 4:2:0 needs no padding and is the cheapest encode on a NEON-less ARM11; the size/CPU saving at 96 Kpx is worth more than the chroma resolution at stream bitrates. |
| D8 | Optimised Huffman **off**, standard tables, no restart markers (§4). | Optimised Huffman and restart intervals for smaller, resynchronisable streams. | Optimisation is a second pass over every coefficient — CPU the 25%-of-one-core budget does not have — and restart markers only help a partial-stream design that D1 already rejected. |
| D9 | De-rotation and colour conversion happen **console-side**, in the slice converter; the wire image is upright RGB-origin JPEG (§3.1, §4). | Ship the framebuffer's native rotated layout (WCF1 style) and let the viewer rotate. | That was defensible for raw frames; for JPEG it is impossible — you cannot JPEG-encode a rotated frame and rotate the JPEG — so conversion had to move console-side the moment JPEG was chosen. |
| D10 | The ladder has **6 fixed rungs** (R0–R5) with fps ∈ {30,20,15,10}, quality ∈ {80,70,55,40}, bottom ∈ {10,5,2,0} (§5.2). | A continuous governor that dials fps and quality independently in fine steps. | A closed table is auditable against the §4.1 ceilings by inspection and can be logged as one letter per change; a continuous controller's reachable states cannot be enumerated, so its ceiling compliance cannot be proven. |
| D11 | Shed order is bottom rate → quality → frame rate, matching DESIGN §3.3 (§5.2). | Frame rate first (keep quality, accept a slideshow). | A smooth stream at lower quality reads as "the console, live"; a choppy high-quality stream reads as broken — and bottom rate is free to shed because the bottom screen is the secondary view. |
| D12 | Hysteresis is **asymmetric**: down at > 25% CPU instantly, up only after 10 consecutive clean seconds at ≤ 15% CPU, plus a 10 s post-step-down dwell (§5.3–5.4). | Symmetric thresholds (e.g. up and down both at 25%) with a short debounce. | Symmetric thresholds with any debounce short enough to feel responsive will limit-cycle around a boundary workload; the 10-point dead band plus 10 s of *consecutive* cleanliness makes steady-state oscillation arithmetically unreachable. |
| D13 | Governor steps are **one rung per evaluation tick** (500 ms), even on hard triggers (§5.3). | Jump straight to the floor on a hard trigger (e.g. CPU > 40%). | One-rung steps find the highest sustainable rung; a jump to the floor over-sheds, then pays the full 10 s-per-rung climb back, turning one spike into ~50 s of degraded stream. |
| D14 | Every connection **starts at R2** and climbs (§5.5). | Start at R0 (the target) and step down if needed, or resume the previous session's rung. | Starting safe protects the game during the exact seconds the user is watching the console respond to a new connection; the climb to a sustainable R0 costs ~20 s of slightly-lower rate, once. |
| D15 | Send path is a **fixed 256 KiB byte ring, enqueue-whole-frame-or-drop**, with a 250 ms send timeout that closes a stalled connection (§3.3, §5.4). | A deep per-frame queue (e.g. 30 frames) that rides out Wi-Fi stalls. | A deep queue converts a stall into seconds of latency the viewer can never recover; a live viewer's correct behaviour on a stall is to drop or disconnect, never to show the past. |
| D16 | Discovery probe/response live on a **separate UDP port (39734)**, per the coordinator pin (§6.1). | Probe on the TCP data port (WCF1-spike style: a connect attempt *is* the probe). | A TCP-connect probe cannot carry the nonce, the advertised port, or the version, and each probe costs the console a half-open connection; the UDP design answers all three in 12 bytes and works while a stream is live. |
| D17 | The console **never sends beacons**; discovery is purely viewer-driven query/response (§6.1, §6.5). | Console-side periodic broadcast beacons (the Witness model) as the primary mechanism, with probes as backup. | The Witness's beacons were received zero times across every run (DESIGN §4.2) — the mechanism is not "less reliable", it is *empirically absent* on this network, so it does not get to be anyone's backup either. |
| D18 | The sweep is **unicast, /24, 64 probes/s, two rounds**, then manual (§6.4.3). | Faster sweep (e.g. 500+/s or fully parallel connects), or an unbounded retry loop. | 64/s finds the console in ~5.5 s worst case without being visible to the LAN or the sysmodule; an unbounded loop would strand the user in automation when the correct next step is the manual floor. |
| D19 | Last-known IP is **persisted only after the first CRC-valid frame**, not on probe response or TCP connect (§6.4.4). | Persist on probe response (faster "success"). | Anything on the LAN can answer a probe or open a port; only a device that streams valid WCF2 frames has proven it is the console, and last-known is the first thing every future session trusts. |
| D20 | Manual entry takes an **IPv4 literal only** and goes **straight to TCP connect on 39733** — no hostname, no probe (§6.4.6). | Resolve hostnames, and probe first to learn a possibly non-default port. | Manual entry is the floor that must work when every assumption has failed; DNS and probe round-trips are two more assumptions, and a reconfigured-port console is discoverable by the automated stack instead (§7). |
| D21 | The data channel has **no upstream messages at all** — connection *is* the subscription (§1.3). | A small command channel (viewer requests rung, screens, quality). | Every upstream message is parser surface in a sysmodule and a way for a buggy viewer to spend console CPU; config belongs in `config.txt` at boot, and the governor already owns quality. |
| D22 | WCF2 is **not backward compatible** with WCF1; a WCF1 magic gets a specific "legacy console" message, not a decode attempt (§2.10). | A dual-mode viewer/console that speaks both protocols. | WCF1 was a spike proof with a ~6 fps ceiling; carrying it forward doubles the test matrix of every future build to preserve a format whose only job was to be replaced. |
| D23 | `STREAM_END` is an in-band packet with `payload_len == 0`, the only legal zero-length payload (§2.4). | Just close the TCP connection to signal the end. | A bare close is indistinguishable from a crash or a network drop, and the viewer's auto-reconnect behaviour differs between the two; one flagged packet makes the distinction free. |
| D24 | Memory is **one static arena, allocated at init, ~0.57 MiB of the 1.5 MiB ceiling, no per-frame allocation** (§3.3). | Allocate per frame from the heap and free after send (simpler code), sized to content. | Per-frame allocation in a sysmodule is how you get fragmentation death in hour two of a soak test; the static arena makes the §4.1 ceiling a fact about the binary, not about its runtime history. |
| D25 | Coordinator pin: **accepted as specified, no defect found** (PROTOCOL §10). | — (No alternative; the pin's port split, packet shapes, and broadcast demotion all survived review.) | The two gaps in the pin (nonce byte order, response addressing) close without changing any pinned byte: the nonce is opaque-with-verbatim-echo, and the response is pinned to the probe's source IP and source port. |

## Addendum — 2026-12-11 (Shift 2, lane ALIGN-V2): discovery protocol version aligned to 2

| # | Decision | Rejected alternative | Why (one line) |
|---|---|---|---|
| D26 | Discovery protocol version is **2** everywhere: viewer pin, both responder headers, and all call sites align to PROTOCOL.md §6 (lines 25/550/578), which already pinned 2 as normative. | Align down to 1 (the viewer's and spike2-disc's stale WCF1 pin). | PROTOCOL.md is the pinned normative spec and the streaming module + spike2-full already spoke 2; the split only "worked" because the viewer never checked the version byte (FIX-C2b evidence, `lanes/s2-fix-discovery/FIX-DISCOVERY.md`). |

Evidence (lane `lanes/s2-align-v2/`, report `ALIGN-V2.md`): aligned viewer
integrated into `lanes/discovery-viewer/discovery.py` (SHA-256 feb690e7…cbf8);
selftest 4/4 with its responder at v2; 60,000-case mutation sweep, 0 crashes /
0 malformed acceptances; all five C2 repro files rejected, including the v1
repro. Console trees were NOT edited: ready-to-apply patches for spike2-disc
and module-stream are in the lane, verified on copies; a host responder rebuilt
from the patched spike2-disc copy answers the §6.1 worked example byte-exactly
with version 2, and the aligned viewer rejects a v1 responder per §6.2.
spike2-full needed no patch (header and call site already 2).

## Addendum — 2026-12-11 (Shift 2, lane FIX-DISC-PERSIST): identity rule applied inside discovery.py itself

| # | Decision | Rejected alternative | Why (one line) |
|---|---|---|---|
| D27 | The persistence rule of D19 binds **discovery.py's own stack**, not just the session layer that wraps it: a bare TCP connect inside `find_console`/`probe` is a **hint only** — it triggers a validation attempt (fresh strict UDP probe, then a CRC-valid WCF2 frame wait) and never a `save_state` on its own; every `save_state` call site in discovery.py now sits behind a valid discovery reply or a CRC-valid WCF2 frame. | Leaving discovery.py's TCP fallback persisting on a bare connect and relying on callers to use the session layer (FIX-C4's wrap-only enforcement). | The raw module is imported directly by harnesses and future viewers; a rule enforced only in a wrapper is one import away from being bypassed, and C4's S4b proved the raw path persisted a dumb listener as last-known. |

Evidence (lane `lanes/s2-fix-persist/`, report `PERSIST.md`): discovery
selftest 5/5 under the new semantics (case (b) re-pointed at a proper
discovery responder per FIX-SESSION.md's preferred fix; new case (e)
asserts hint-only for a bare-TCP device); C4's S4b re-run against raw
discovery.py passes all three variants (impostor at stale IP no longer
persisted, real console swept and pinned; impostor alone → `None`, no
state file); FIX-C2b mutation spot-check, 12,000 cases, 0 crashes /
0 malformed acceptances, all five C2 repros still rejected.

## Addendum — 2026-12-11 (Shift 2, lane DOC-FIX): PROTOCOL §5.2 defaults text corrected (stale text, not a behaviour change)

| # | Decision | Rejected alternative | Why (one line) |
|---|---|---|---|
| D28 | PROTOCOL.md §5.2's no-config defaults sentence is **corrected to match the shipped truth**: cap 30 fps, cap quality **75**, **top screen only** (R0/q80 ineligible by default; effective ceiling R1). The old text said: "cap 30 fps, cap quality 80, both screens enabled — i.e. the full ladder." That text was **stale**; the shipped code, ARCHITECTURE §5 and the shipped `config.txt` all said 75 + top-only all along, so **no behaviour changed** — only the stale sentence was brought in line. | Silently rewriting §5.2 with no record, or changing the code/defaults to match the old sentence (75 is the ladder ceiling set in R1 / the shipped config). | CONFIG-TESTS.md (lane `s2-config`, findings M1/M2) measured code + ARCH + shipped config agreeing on 75/top-only against PROTOCOL alone; a correction with no addendum would falsify the history of what §5.2 used to claim. |
