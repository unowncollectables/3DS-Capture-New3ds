#!/usr/bin/env python3
"""selftest_simulator.py -- the fidelity proof for console_simulator2.py
(was lanes/simulator-v2/selftest.py; recovered from Ghost's Drive).

Starts the simulator as a subprocess (ephemeral data/discovery ports,
control file in a temp dir), captures its stream with the INDEPENDENT
reference parser (reference_parser.py, written from PROTOCOL.md, no
shared code with the emitter), and verifies:

  1. CRC test vector crc32("123456789") == 0xCBF43926 (SS2.7).
  2. The spec's worked 32-byte header example parses byte-for-byte
     with every stated field (SS2.8).
  3. Discovery: probe "WCFP?"+nonce -> response bytes EXACTLY
     "WCFP!"+nonce+LE data port+version 2 (SS6.1 worked shape);
     malformed probes are silently discarded (SS6.1).
  4. Stream: every header re-packs byte-for-byte from its parsed
     fields; CRC of every payload verifies; every payload is a
     complete baseline JPEG (SOI FFD8 / EOI FFD9); both screens
     present with pinned dimensions; slice_count == 8, slice_index
     == 0, colour_format == 0; quality is a ladder quality; the
     first frame of each screen carries CONFIG_CHANGED (SS2.4);
     per-screen counters advance by exactly 1 with no gaps.
  5. Forced drop: control-file "drop 3 top" -> the next sent top
     frame shows a counter gap of exactly 3 AND DROP_BEFORE set
     (SS2.5/SS2.4).
  6. Rung change: control-file "rung 0" -> subsequent top frames are
     quality 80 with CONFIG_CHANGED set on the first (SS5.2/SS2.4).

Prints one measured PASS line (or FAIL lines) and exits 0/1.
Standard library only.
"""

import os
import socket
import struct
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reference_parser as rp

HERE = os.path.dirname(os.path.abspath(__file__))
LADDER_QUALITIES = {80, 70, 55, 40}
NONCE = 0xDEADBEEF  # SS6.1 worked-example nonce bytes EF BE AD DE (LE)


class FakeUDP:
    """Stand-in UDP socket for environments where the kernel blocks
    UDP sendto: recvfrom() hands the responder loop scripted
    datagrams, sendto() records what the responder emitted."""

    def __init__(self, packets):
        self._packets = list(packets)
        self.sent = []

    def setsockopt(self, *a):
        pass

    def bind(self, *a):
        pass

    def settimeout(self, *a):
        pass

    def recvfrom(self, _n):
        if self._packets:
            return self._packets.pop(0)
        time.sleep(0.02)
        raise socket.timeout

    def sendto(self, data, dest):
        self.sent.append((data, dest))
        return len(data)

    def close(self):
        pass


def check_discovery_fake_transport(data_port, expected, errors):
    """Run console_simulator2's real discovery_loop over a FakeUDP:
    one valid probe (SS6.1 worked-example nonce) and one malformed
    8-byte probe. The valid probe must produce exactly `expected`
    bytes, addressed back to the probe's source; the malformed one
    must produce nothing."""
    import threading
    import types
    import console_simulator2 as sim2

    args = types.SimpleNamespace(
        host="127.0.0.1", port=data_port, discovery_port=0,
        rung=2, fps=0, quality=0, bottom_fps=None, frames=0,
        ladder_interval=0, control_file=None, stdin_control=False,
        no_helper=False)
    sim = sim2.Simulator(args)
    src = ("127.0.0.1", 50000)
    fake = FakeUDP([(rp.build_probe(NONCE), src),
                    (b"WCFP?" + b"\x01\x02\x03", src)])
    thread = threading.Thread(target=sim.discovery_loop,
                              kwargs={"log": lambda *a: None,
                                      "sock": fake},
                              daemon=True)
    thread.start()
    deadline = time.time() + 10
    while time.time() < deadline and not fake.sent:
        time.sleep(0.02)
    time.sleep(0.3)  # let the malformed probe be processed too
    sim.stop_flag.set()
    thread.join(timeout=5)
    if len(fake.sent) != 1:
        errors.append(f"discovery (fake transport): expected exactly "
                      f"1 response, got {len(fake.sent)}")
        return "FAILED"
    resp, dest = fake.sent[0]
    if resp != expected:
        errors.append(f"discovery (fake transport) bytes wrong: got "
                      f"{resp.hex(' ')} want {expected.hex(' ')}")
        return "FAILED"
    if dest != src:
        errors.append(f"discovery response not unicast to probe "
                      f"source: dest={dest} want={src}")
        return "FAILED"
    port, version = rp.validate_response(resp, NONCE)
    return f"port={port} version={version} bytes_exact " \
           f"(fake transport: VM blocks UDP sendto, EPERM)"


def free_port(socktype):
    s = socket.socket(socket.AF_INET, socktype)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def check_frame_basics(frame, errors, tag):
    if rp.repack_header(frame) != frame.raw_header:
        errors.append(f"{tag}: header does not re-pack byte-for-byte: "
                      f"{frame!r}")
    if not frame.crc_ok:
        errors.append(f"{tag}: payload CRC mismatch: {frame!r}")
    exp_slices = 4 if (frame.flags & rp.FLAG_RES_HALF) else 8
    if frame.slice_index != 0 or frame.slice_count != exp_slices \
            or frame.colour_format != 0:
        errors.append(f"{tag}: slice/colour fields wrong: {frame!r}")
    if frame.quality not in LADDER_QUALITIES:
        errors.append(f"{tag}: quality {frame.quality} not a ladder "
                      f"quality")
    if frame.payload_len and (
            frame.payload[:2] != b"\xff\xd8"
            or frame.payload[-2:] != b"\xff\xd9"):
        errors.append(f"{tag}: payload is not a complete JPEG "
                      f"(SOI/EOI): {frame!r}")


def check_halfres_units(errors):
    """Half-res unit checks (amendment S4): downsample math is the
    truncating box-mean of the console reference, and the independent
    parser accepts legal half triples while rejecting RES_HALF/dims
    mismatches and illegal triples."""
    import struct as _st
    import console_simulator2 as sim2
    # 2x2 blocks with sums not divisible by 4 prove truncation:
    # block pixels (255,0,0),(0,255,0),(0,0,255),(10,20,30) ->
    # ((255+0+0+10)//4, (0+255+0+20)//4, (0+0+255+30)//4) = (66,68,71)
    src = bytes((255, 0, 0, 0, 255, 0, 0, 0, 255, 10, 20, 30))
    out = sim2.downsample2x(src, 2, 2)
    if out != bytes((66, 68, 71)):
        errors.append(f"downsample2x truncating box-mean wrong: {list(out)}")
    # Parser: build headers by hand (independent of the emitter).
    def hdr(screen, w, h, flags, payload=b"\xff\xd8\xff\xd9"):
        import zlib as _z
        return _st.pack("<4sBBBBIBBBBHHIII", b"WCF2", 2, 32, screen,
                        flags, 7, 0, 4 if (w, h) in ((200, 120), (160, 120)) else 8,
                        70, 0, w, h, len(payload),
                        0, _z.crc32(payload) & 0xFFFFFFFF), payload
    for screen, w, h in ((0, 200, 120), (1, 160, 120)):
        raw, pl = hdr(screen, w, h, rp.FLAG_RES_HALF)
        f = rp.parse_packet(raw, pl)
        if not (f.crc_ok and rp.is_half_res(screen, f.width, f.height)):
            errors.append(f"parser rejected legal half triple {(screen, w, h)}")
    for screen, w, h, fl, why in (
            (0, 200, 120, 0, "half dims without RES_HALF"),
            (0, 400, 240, rp.FLAG_RES_HALF, "RES_HALF on full dims"),
            (0, 160, 120, rp.FLAG_RES_HALF, "bottom half dims on top"),
            (1, 200, 120, rp.FLAG_RES_HALF, "top half dims on bottom"),
            (0, 100, 60, rp.FLAG_RES_HALF, "quarter-res triple"),
            (0, 400, 120, 0, "mixed dims")):
        raw, pl = hdr(screen, w, h, fl)
        try:
            rp.parse_packet(raw, pl)
            errors.append(f"parser accepted illegal frame: {why}")
        except rp.DesyncError:
            pass
    return "downsample_trunc_ok parser_legal4_ok parser_illegal6_rejected"


def jpeg_dims(payload):
    """(w,h) from a JPEG SOF0/2 segment, stdlib only (selftest is
    stdlib-only; this proves the emitted JPEG really is half-size)."""
    i = 2
    while i + 9 < len(payload):
        if payload[i] != 0xFF:
            i += 1
            continue
        marker = payload[i + 1]
        if marker in (0xC0, 0xC1, 0xC2):
            h = (payload[i + 5] << 8) | payload[i + 6]
            w = (payload[i + 7] << 8) | payload[i + 8]
            return w, h
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        seglen = (payload[i + 2] << 8) | payload[i + 3]
        i += 2 + seglen
    return None


def main():
    errors = []
    stats = {}
    stats["half_units"] = check_halfres_units(errors)

    # 1 + 2: spec vectors, no simulator involved.
    if not rp.check_crc_test_vector():
        errors.append("CRC test vector failed: "
                      "crc32('123456789') != 0xCBF43926")
    if not rp.check_worked_example():
        errors.append("SS2.8 worked header example failed to parse "
                      "with the stated fields")

    data_port = free_port(socket.SOCK_STREAM)
    disc_port = free_port(socket.SOCK_DGRAM)
    tmp = tempfile.mkdtemp(prefix="sim2-selftest-")
    control = os.path.join(tmp, "control.txt")
    with open(control, "w", encoding="utf-8") as fh:
        fh.write("")

    proc = subprocess.Popen(
        [sys.executable, "-u",
         os.path.join(HERE, "console_simulator2.py"),
         "--host", "127.0.0.1", "--port", str(data_port),
         "--discovery-port", str(disc_port),
         "--control-file", control],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        # Open the stream connection, retrying ONLY on
        # ConnectionRefusedError (listener not up yet -- a refused
        # connect creates no session on the simulator). The first
        # successful connection IS the stream connection and is held
        # for the whole test. There is deliberately no throwaway
        # listener-probe connection any more: a probe connect+close
        # becomes a real (if brief) viewer session on the simulator,
        # and until the simulator's serve thread notices the probe
        # is gone (a failed send) and clears its active-connection
        # slot, the REAL connection is accepted and immediately
        # closed as a "second viewer" (SS1.2) -- the client then
        # reads EOF, ConnectionError('peer closed the connection'),
        # before a single frame. The old code raced exactly that
        # window against a fixed time.sleep(0.1) after the discovery
        # step; the window is the probe session's teardown latency,
        # which is scheduling-dependent (measured ~15 ms idle,
        # >100 ms under CPU load), so no fixed sleep can close it
        # (S6-CONNERR: mechanism reproduced deterministically at
        # short probe->real gaps; the sleep is gone, the race with
        # it). Holding this connection while discovery runs below
        # is safe: the simulator streams into the socket buffer
        # meanwhile (its per-send timeout is 250 ms but the
        # loopback buffer absorbs far longer than the ~1 s the
        # discovery step takes, S6-CONNERR stall measurements),
        # and the frames read in phase 4 are this connection's
        # genuine first frames.
        deadline = time.time() + 15
        sock = None
        while sock is None:
            try:
                sock = socket.create_connection(
                    ("127.0.0.1", data_port), timeout=0.5)
            except ConnectionRefusedError as exc:
                if time.time() > deadline or proc.poll() is not None:
                    raise RuntimeError("simulator did not start "
                                       "listening") from exc
                time.sleep(0.1)
        sock.settimeout(10)

        # 3: discovery, exact bytes. First try the real UDP wire.
        # NOTE: this VM blocks UDP sendto outright (EPERM, verified
        # for C binaries too), so if the probe cannot even be sent,
        # fall back to driving the simulator's real responder loop
        # through a fake transport and validate the bytes it emits
        # with the independent parser -- the responder code path is
        # identical; only the kernel UDP hop is substituted.
        expected = b"WCFP!" + struct.pack("<I", NONCE) + \
            struct.pack("<H", data_port) + bytes((2,))
        wire_ok = False
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.settimeout(5)
        try:
            udp.sendto(rp.build_probe(NONCE), ("127.0.0.1", disc_port))
            resp, _src = udp.recvfrom(64)
            wire_ok = True
            if resp != expected:
                errors.append(
                    f"discovery response bytes wrong: got "
                    f"{resp.hex(' ')} want {expected.hex(' ')}")
            else:
                port, version = rp.validate_response(resp, NONCE)
                stats["discovery"] = f"port={port} version={version} " \
                                     f"bytes_exact_on_wire"
            # Malformed probe (8 bytes) must be silently discarded.
            udp.settimeout(0.6)
            udp.sendto(b"WCFP?" + b"\x01\x02\x03",
                       ("127.0.0.1", disc_port))
            try:
                junk, _ = udp.recvfrom(64)
                errors.append(f"malformed probe got a reply: {junk!r}")
            except socket.timeout:
                pass
        except PermissionError:
            pass  # VM blocks UDP egress; fake-transport path below
        finally:
            udp.close()
        if not wire_ok and not any("discovery" in e for e in errors):
            stats["discovery"] = check_discovery_fake_transport(
                data_port, expected, errors)

        # 4: stream basics (on the connection opened above -- the
        # only data connection this test ever makes, S6-CONNERR).
        frames = []
        deadline = time.time() + 30
        while time.time() < deadline:
            frames.append(rp.read_frame(sock))
            tops = [f for f in frames if f.screen_id == 0]
            bots = [f for f in frames if f.screen_id == 1]
            if len(tops) >= 6 and len(bots) >= 3:
                break
        tops = [f for f in frames if f.screen_id == 0]
        bots = [f for f in frames if f.screen_id == 1]
        if len(tops) < 6 or len(bots) < 3:
            errors.append(f"too few frames: top={len(tops)} "
                          f"bottom={len(bots)}")
        for i, f in enumerate(frames):
            check_frame_basics(f, errors, f"frame[{i}]")
        for name, seq in (("top", tops), ("bottom", bots)):
            if not seq:
                continue
            if not (seq[0].flags & rp.FLAG_CONFIG_CHANGED):
                errors.append(f"{name}: first frame of connection "
                              f"lacks CONFIG_CHANGED")
            for prev, cur in zip(seq, seq[1:]):
                gap = rp.counter_gap(cur.frame_counter,
                                     prev.frame_counter)
                if gap != 0:
                    errors.append(f"{name}: unexpected counter gap "
                                  f"{gap} between {prev.frame_counter} "
                                  f"and {cur.frame_counter}")
        stats["phase1_frames"] = len(frames)
        stats["top_counters"] = (tops[0].frame_counter,
                                 tops[-1].frame_counter) if tops else None
        stats["bottom_counters"] = (bots[0].frame_counter,
                                    bots[-1].frame_counter) if bots else None
        last_top = tops[-1].frame_counter if tops else None

        # 5: forced drop of 3 top frames.
        with open(control, "w", encoding="utf-8") as fh:
            fh.write("drop 3 top\n")
        drop_seen = None
        deadline = time.time() + 30
        while time.time() < deadline and drop_seen is None:
            f = rp.read_frame(sock)
            check_frame_basics(f, errors, "drop-phase")
            if f.screen_id == 0:
                gap = rp.counter_gap(f.frame_counter, last_top)
                if gap is not None and gap > 0:
                    drop_seen = (gap, bool(f.flags & rp.FLAG_DROP_BEFORE))
                last_top = f.frame_counter
        if drop_seen is None:
            errors.append("forced drop: no counter gap observed")
        elif drop_seen != (3, True):
            errors.append(f"forced drop: expected gap=3 + DROP_BEFORE, "
                          f"got gap={drop_seen[0]} "
                          f"DROP_BEFORE={drop_seen[1]}")
        else:
            stats["forced_drop"] = "gap=3 DROP_BEFORE=set"

        # 6: rung change to R0 -> quality 80 + CONFIG_CHANGED.
        with open(control, "w", encoding="utf-8") as fh:
            fh.write("rung 0\n")
        rung_seen = None
        deadline = time.time() + 30
        while time.time() < deadline and rung_seen is None:
            f = rp.read_frame(sock)
            check_frame_basics(f, errors, "rung-phase")
            if f.screen_id == 0 and f.quality == 80:
                rung_seen = bool(f.flags & rp.FLAG_CONFIG_CHANGED)
        if rung_seen is None:
            errors.append("rung 0: no quality-80 top frame observed")
        elif not rung_seen:
            errors.append("rung 0: first quality-80 top frame lacks "
                          "CONFIG_CHANGED")
        else:
            stats["rung_change"] = "R2->R0 quality=80 CONFIG_CHANGED=set"

        # 7: half-res phase -- control "half on": frames must arrive
        # at 200x120 / 160x120 with RES_HALF set, slice_count 4,
        # CONFIG_CHANGED on the first half frame per screen, counters
        # still gap-free, and the JPEG payloads really half-size.
        with open(control, "w", encoding="utf-8") as fh:
            fh.write("rung 2\nhalf on\n")  # R2: bottom delivery proven
            # (at R0's 30 fps top rate the scheduler starves bottom)
        half_seen = {0: 0, 1: 0}
        half_cc = {0: False, 1: False}
        last_half = {}
        deadline = time.time() + 30
        while time.time() < deadline and not all(
                v >= 3 for v in half_seen.values()):
            f = rp.read_frame(sock)
            check_frame_basics(f, errors, "half-phase")
            if not (f.flags & rp.FLAG_RES_HALF):
                continue  # in-flight full frame from before the switch
            exp = rp.HALF_DIMS[f.screen_id]
            if (f.width, f.height) != exp:
                errors.append(f"half-phase: screen {f.screen_id} dims "
                              f"{f.width}x{f.height} != {exp}")
            if jpeg_dims(f.payload) != exp:
                errors.append(f"half-phase: JPEG SOF dims "
                              f"{jpeg_dims(f.payload)} != header {exp}")
            if half_seen[f.screen_id] == 0:
                half_cc[f.screen_id] = bool(
                    f.flags & rp.FLAG_CONFIG_CHANGED)
            if f.screen_id in last_half:
                gap = rp.counter_gap(f.frame_counter,
                                     last_half[f.screen_id])
                if gap != 0:
                    errors.append(f"half-phase: counter gap {gap} on "
                                  f"screen {f.screen_id}")
            last_half[f.screen_id] = f.frame_counter
            half_seen[f.screen_id] += 1
        if not all(v >= 3 for v in half_seen.values()):
            errors.append(f"half-phase: too few half frames {half_seen}")
        elif not all(half_cc.values()):
            errors.append(f"half-phase: first half frame per screen "
                          f"lacks CONFIG_CHANGED: {half_cc}")
        else:
            stats["half_stream"] = (
                f"top200x120={half_seen[0]} bottom160x120={half_seen[1]} "
                f"RES_HALF=set slice_count=4 jpeg_sof_ok "
                f"CONFIG_CHANGED=set counters_gapfree")
        sock.close()
    except Exception as exc:  # noqa: BLE001 - report any failure
        errors.append(f"selftest exception: {exc!r}")
    finally:
        proc.terminate()
        try:
            out, _ = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, _ = proc.communicate()
        if errors:
            print("---- simulator output ----")
            print(out)

    if errors:
        for err in errors:
            print(f"FAIL selftest: {err}")
        return 1
    print(f"PASS selftest crc_vector=0xCBF43926 worked_example=ok "
          f"discovery={stats.get('discovery')} "
          f"frames_phase1={stats.get('phase1_frames')} "
          f"top_counters={stats.get('top_counters')} "
          f"bottom_counters={stats.get('bottom_counters')} "
          f"headers_byte_exact crc_all_ok jpeg_soi_eoi_ok "
          f"forced_drop={stats.get('forced_drop')} "
          f"rung_change={stats.get('rung_change')} "
          f"half_units={stats.get('half_units')} "
          f"half_stream={stats.get('half_stream')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
