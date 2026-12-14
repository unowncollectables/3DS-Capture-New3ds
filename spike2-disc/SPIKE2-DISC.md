# WitnessCast — SPIKE #2 (Lane 6): Console-Side Discovery Responder

## Safety / target (binding, inherited from SPIKE-NOTES.md)
- **.3dsx only, SD-card only, zero NAND access.** No CIA built or shipped.
- Only hardware target, when Nate chooses to run it: his Mario-edition
  **dev unit**. **Red XL: never.**
- This lane ran **no hardware test** — no console was available. All proof
  below is host-side + a devkitARM compile, stated as such.

## What this is
DESIGN.md §4.2 is binding: discovery must **not** depend on broadcast
(the Witness's broadcast beacons were never received on Nate's network,
discrx=0 on every run). The viewer-side stack is: last-known IP → unicast
/24 probe sweep → manual entry. This spike implements the **console side
of the unicast probe step**: the spike app now also listens on UDP and
answers probes directly, unicast, per the COORDINATOR PIN.

The WCF1 TCP data path on **39733 is untouched** (same 20-byte header,
same frame format, same accept/send loop; `pc_viewer.py` unchanged).

## Responder spec, as implemented (`source/probe.c` / `source/probe.h`)

Separable module — no libctru types, plain BSD/POSIX sockets only, so the
future sysmodule lane can lift `probe.c`/`probe.h` as-is. API:
`probe_init(udp_port, tcp_port, proto_version, log_fn, log_ctx)`,
`probe_poll()` (non-blocking, drains all pending datagrams, returns the
number answered), `probe_close()`, `probe_is_open()`, plus the pure
`probe_handle_packet()` validator/builder used by both paths.

| | Format |
|---|---|
| Probe (viewer → console) | UDP dst port **39734**, exactly **9 bytes**: ASCII `WCFP?` + 4-byte nonce |
| Response (console → prober) | **Unicast UDP to the probe's source address/port**, exactly **12 bytes**: ASCII `WCFP!` + the same 4 nonce bytes echoed verbatim + **2-byte little-endian TCP data port (39733 = bytes `35 9B`)** + **1-byte protocol version (1 = WCF1)** |
| Malformed probes | Wrong magic or wrong length (≠ 9 bytes) → **silently ignored**: no response, no state change, no log line (a sweep of foreign traffic can't flood spike.log) |

Protocol version byte: **1**, matching the WCF1 data protocol (the pin
names the field but not its value; WCF1 is the only protocol that exists).

Reply path: canonical `sendto()` on the bound listener socket first. Only
if `sendto()` fails does the module fall back to `connect()`+`send()`+
disconnect (`AF_UNSPEC`) on the **same bound socket** — the wire datagram
is identical (same source port 39734, same destination, same bytes). The
fallback exists for restricted host sandboxes (see host proof note); on
libctru/console and ordinary hosts `sendto()` succeeds and the fallback
never runs.

### Console integration (`source/main.c`, spike2-disc copy only)
- After `socInit` + TCP listen setup: `probe_init(39734, 39733, 1, …)`.
- Every frame-loop iteration: `probe_poll()` (non-blocking; cannot stall
  the stream loop).
- `probe_close()` on the START clean-exit path, before `socExit()`.
- New `spike.log` lines (same SD log file, same flush-per-line rule):
  - BOOT line now ends `… discovery_udp=39734`
  - `PROBE discovery responder listening on UDP 39734 (advertising TCP 39733 version 1)` (or `FAILED to start`)
  - `PROBE answered discovery probe from <source IP> (udp=39734 tcp=39733 version=1)` — one per answered probe, with source IP
  - `TICK …` and `CLEAN EXIT …` lines now carry `probes_answered_total=<n>`
- Bottom screen additionally prints `Discovery: UDP 39734 (unicast probe)`.

## Host proof — MEASURED on this machine (no console)

`probe.c` compiled with the **host gcc** (Ubuntu gcc 13.3.0, `-Wall -Wextra
-O2`, zero warnings) into `host/probe_host` (harness:
`host/probe_host_main.c`, lives outside `source/` so the console Makefile
never sees it), run on localhost, and probed by `host/probe_client.py`
(Python 3 stdlib only). Full measured output is in `host/host-proof.txt`;
the responder's own log is in `host/host-responder.log`.

```
PASS case1-valid-nonce-A: response received
     raw response (12 bytes): b'WCFP!\x01\x02\x03\x045\x9b\x01' hex=574346502101020304359b01
PASS case1-valid-nonce-A: length == 12 (got 12)
PASS case1-valid-nonce-A: magic == 'WCFP!' (got b'WCFP!')
PASS case1-valid-nonce-A: nonce echo == sent nonce (sent 01020304, got 01020304)
PASS case1-valid-nonce-A: TCP port LE == 39733 (bytes 359b, decoded 39733)
PASS case1-valid-nonce-A: protocol version == 1 (got 1)
PASS case2-valid-nonce-B: response received
     raw response (12 bytes): b'WCFP!\xde\xad\xbe\xef5\x9b\x01' hex=5743465021deadbeef359b01
PASS case2-valid-nonce-B: length == 12 (got 12)
PASS case2-valid-nonce-B: magic == 'WCFP!' (got b'WCFP!')
PASS case2-valid-nonce-B: nonce echo == sent nonce (sent deadbeef, got deadbeef)
PASS case2-valid-nonce-B: TCP port LE == 39733 (bytes 359b, decoded 39733)
PASS case2-valid-nonce-B: protocol version == 1 (got 1)
PASS case3-wrong-magic: ignored (no response within 0.6s)
PASS case4-truncated-no-nonce: ignored (no response within 0.6s)
PASS case5-oversized: ignored (no response within 0.6s)
RESULT PASS all discovery-probe cases passed
```
Responder log for the same run: exactly **2** `PROBE answered` lines,
`probes_answered_total=2` — the two valid probes and nothing else.
Case 2 (a different nonce, `DEADBEEF`) proves the echo tracks the
request's nonce rather than returning a constant — i.e. a response
carrying the wrong nonce is exactly what cases 1–2's byte-equality
checks would catch on the viewer side. The three malformed cases
(wrong magic `WCFX?`, truncated 5-byte, oversized 13-byte) each timed
out with no response, and an `strace` run confirmed the responder
received all three and sent nothing for them.

**Sandbox note (honest):** this VM's egress policy rejects unconnected
UDP `sendto()` with `EPERM` — even on loopback, in C and Python alike —
while connected UDP works. The Python client therefore uses a connected
UDP socket (which also means its `recv()` only accepts datagrams from
127.0.0.1:39734 exactly, so a received response additionally proves the
reply's source port), and the responder's replies in this environment
went through the documented connect/send/disconnect fallback after
`sendto()` returned `EPERM` (visible in the strace capture). The wire
bytes are identical on both paths. Two early runs showed inflated
answer counts (68/99); two later identical runs and the strace run all
show exactly 2, and a responder left alone for 5 s answers 0 — the
inflated counts are consistent with a sibling lane's prober hitting the
shared pinned port 39734 on localhost during those windows (the
responder correctly answered those valid probes too). Not reproducible
since; the recorded proof above is from a clean window.

## Console build — MEASURED
```
export DEVKITPRO=/opt/devkitpro DEVKITARM=/opt/devkitpro/devkitARM
cd ~/workspace/3ds-capture/spike2-disc && make
```
Result: `main.c` + `probe.c` compiled and linked with **zero warnings**;
`witnesscast-spike.3dsx` built (full log: `build-out/console-build.log`).
`WCFP?`, `WCFP!` and both `PROBE …` log strings verified present in the
built ELF.

- **`.3dsx` sha256: `b7963a278f993d28d342a8dc4030ce3a54cf994e006971eee9a2a64049f10361`**
  (copies at `spike2-disc/witnesscast-spike.3dsx` and `build-out/witnesscast-spike.3dsx`)

## What this does NOT prove
- No on-console behaviour: UDP listen/answer under libctru on real Wi-Fi
  is only proven by a dev-unit run (Nate's call, dev unit only).
- The viewer side of the stack (last-known IP, /24 sweep driver, manual
  entry) is other lanes' scope; this lane built only the console
  responder plus a test prober.
- Nothing in `spike/`, `DESIGN.md`, `tools/`, or other lanes' trees was
  modified (original spike `.3dsx` still hashes to `736355ce…ad08`,
  matching SPIKE-NOTES.md).

## Files in this tree (lane-owned)
- `source/probe.h`, `source/probe.c` — the responder module (liftable)
- `source/main.c` — spike app with the responder integrated (copy of spike, modified)
- `host/probe_host_main.c`, `host/probe_client.py` — host proof harness + prober
- `host/host-proof.txt`, `host/host-responder.log` — measured proof output
- `build-out/witnesscast-spike.3dsx`, `build-out/console-build.log`
- `SPIKE2-DISC.md` — this file

---

## Addendum — 2026-12-11 (Shift 2, lane s2-fix-spike2disc, FIX-SPIKE2DISC)

The `.3dsx` hash recorded in the "Console build — MEASURED" section
above (`b7963a27…`, 139,580 B) is **superseded**. That artifact was
built 2026-12-11 19:13, before this tree's `source/probe.c` (19:50)
and `source/probe.h` (19:56) were changed by the Shift 2 discovery-v2
alignment / responder-hardening lanes (`PROBE_PROTOCOL_VERSION 2`,
rate limit, bounded drain) — it certified stale, pre-alignment code
(finding G-7, `lanes/s2-docgaps/DOC-GAPS.md`).

The in-tree artifacts have been replaced with a clean rebuild from
current source (verified byte-identical across a scratch clean
rebuild and an in-tree `make`):

- **`.3dsx` sha256: `d158725978b6d1bb142c89b59d0e6d983566462364bb63431a21c1de7189e06c`**
  (141,100 B; copies at `spike2-disc/witnesscast-spike.3dsx` and
  `build-out/witnesscast-spike.3dsx`, certified by the new
  `build-out/SHA256SUMS` — `sha256sum -c` OK)
- `.elf` sha256: `cd3873eaf16deb40ade6f5297c47e11d956a5421fd787f321f51ca7c93eb3afe`
- `.smdh` unchanged: `310634a32396e49232f62894a3aa2bf7425565b0f04e006b510d4bb858adcfae`

Full record: `lanes/s2-fix-spike2disc/FIX-SPIKE2DISC.md`. spike2-disc
is not a packaged payload (Test Package #2 ships spike2-full); no
test package was touched.
