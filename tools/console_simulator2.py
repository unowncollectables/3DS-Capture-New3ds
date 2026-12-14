#!/usr/bin/env python3
"""console_simulator2.py -- PC-side fake 3DS console speaking WCF2.

Python 3 standard library ONLY for the simulator itself. (JPEG payloads
come from the ./jpeg_enc C helper -- build tooling, see SIM2.md -- or,
if that binary is missing, from an optional Pillow fallback whose
byte-level caveat is documented in SIM2.md.)

Implements the PINNED protocol in
~/workspace/3ds-capture/lanes/design-protocol/PROTOCOL.md exactly:

  * TCP data server on 39733 (one viewer at a time; a second
    connection is accepted and immediately closed, SS1.2), TCP_NODELAY,
    250 ms per-send timeout (SS1.4), encoding only while a viewer is
    connected (SS1.5).
  * Frame packets: 32-byte header (SS2.3) + one complete baseline JPEG
    (SS2.1, SS4). Per-screen frame_counter consumed at capture-begin
    (SS2.5) so aborted/dropped frames show as gaps; DROP_BEFORE and
    CONFIG_CHANGED flags per SS2.4; payload CRC-32 = zlib crc32 (SS2.7).
  * The adaptive ladder SS5.2 (rungs R0..R5); every connection starts
    at R2 (SS5.5). The governor's signal machinery (SS5.3) is replaced
    here by the ladder SIMULATION controls below -- this is a test
    double for the console, not the console.
  * Discovery responder on UDP 39734 (SS6.1): probe "WCFP?"+nonce
    (exactly 9 bytes) -> "WCFP!"+nonce echo+LE data port+version 2
    (exactly 12 bytes), unicast to the probe's source IP and port,
    rate-limited to 1 response per source IP per 50 ms, running
    concurrently with (and undisturbed by) any data connection.

Synthetic frames are the spikes' patterns, rendered as upright RGB888
with each screen's own frame_counter drawn IN the pattern (16 block
bits along the bottom, as on console):
  * top (400x240): 8 vertical colour bars (y 0..159), sweeping
    vertical white bar, bouncing orange box, green counter blocks
    16x16 at x=10+i*22, y=215 (spike/source/main.c draw_pattern).
  * bottom (320x240): 6 horizontal stripes in the spike2 palette,
    sweeping horizontal white bar, bouncing cyan box, yellow border,
    own counter blocks 14x14 at x=8+i*19, y=218, magenta set /
    dark navy clear (spike2-bottom/source/main.c draw_bottom).
The counter rendered in a frame is the counter value that frame
consumes, so a viewer can cross-check header counter vs picture.

Ladder simulation controls:
  * --ladder-interval S: step DOWN one rung every S seconds until R5,
    then step UP one rung every S seconds until the starting rung,
    repeating (a triangle wave over the ladder).
  * --control-file PATH: the file is polled (~10x/s); whenever its
    contents change, each line is executed as a command:
        rung N            jump to rung N (0..5)
        up / down         step one rung
        drop N [top|bottom|both]   consume-and-drop the next N begun
                          frames of the named screen(s): their counter
                          values are consumed at capture-begin and
                          never sent, so the next sent frame for that
                          screen carries a counter gap + DROP_BEFORE.
  * stdin commands (same syntax) if --stdin-control is given.

Usage:
    python3 console_simulator2.py [--host 0.0.0.0] [--port 39733]
        [--discovery-port 39734] [--rung 2] [--fps F] [--quality Q]
        [--bottom-fps F] [--frames N] [--ladder-interval S]
        [--control-file PATH] [--stdin-control] [--no-helper]
    python3 selftest.py        # the fidelity proof (separate file)
"""

import argparse
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import zlib

# ------------------------------------------------------------ protocol

DATA_PORT = 39733
DISCOVERY_PORT = 39734
VERSION = 2
HEADER_LEN = 32
MAX_PAYLOAD = 163840
SLICE_COUNT = 8

FLAG_DROP_BEFORE = 0x01
FLAG_CONFIG_CHANGED = 0x02
FLAG_STREAM_END = 0x04
FLAG_RES_HALF = 0x08  # amendment S4: flags bit 3, set iff half-res

# SS2.3 header: magic, version, header_len, screen_id, flags,
# frame_counter, slice_index, slice_count, quality, colour_format,
# width, height, payload_len, capture_tick_ms, payload_crc32.
HEADER = struct.Struct("<4sBBBBIBBBBHHIII")
assert HEADER.size == HEADER_LEN

# SS5.2 ladder: rung -> (top_fps, quality, bottom_fps)
RUNGS = [
    (30, 80, 10),   # R0 ceiling
    (30, 70, 5),    # R1
    (20, 70, 5),    # R2 starting rung (SS5.5)
    (20, 55, 2),    # R3
    (15, 55, 0),    # R4 bottom off
    (10, 40, 0),    # R5 floor
]
START_RUNG = 2

SCREENS = {0: (400, 240), 1: (320, 240)}  # screen_id -> (w, h)
# Amendment S4 (PROTOCOL-AMENDMENT-HALFRES.md): half-res dims + slice
# counts. Legal triples: (0,400,240),(0,200,120),(1,320,240),(1,160,120).
HALF_SCREENS = {0: (200, 120), 1: (160, 120)}
SLICE_COUNTS = {False: 8, True: 4}  # half-res 120-line frame: 4 slices


def downsample2x(rgb, w, h):
    """Fused-reference downsample, factor 2: per output pixel, per
    channel, box-mean of the 2x2 source block with truncating integer
    division (acc // 4) -- identical math to the console reference
    (lanes/s3-encopt/src/make_scaled.py / fused_arm.c: acc/area).
    Input/output are upright RGB888 bytes."""
    # Strided-slice implementation of exactly that math (per-byte
    # indexing in pure Python was slow enough to starve the bottom
    # scheduler): deinterleave channels with C-speed slicing, then
    # (a+b+c+d)//4 over the 2x2 block via zip.
    ow, oh = w // 2, h // 2
    out = bytearray(ow * oh * 3)
    rowlen = w * 3
    for oy in range(oh):
        top = rgb[(2 * oy) * rowlen:(2 * oy + 1) * rowlen]
        bot = rgb[(2 * oy + 1) * rowlen:(2 * oy + 2) * rowlen]
        orow = oy * ow * 3
        for c in range(3):
            t, b = top[c::3], bot[c::3]
            vals = bytes((a + d + e + f) // 4 for a, d, e, f in
                         zip(t[0::2], t[1::2], b[0::2], b[1::2]))
            out[orow + c:orow + ow * 3:3] = vals
    return bytes(out)

# ---------------------------------------------------------------- frames

TOP_BARS = [
    (255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0),
    (255, 0, 255), (255, 0, 0), (0, 0, 255), (0, 0, 0),
]
BOT_STRIPES = [
    (128, 0, 255), (255, 0, 128), (0, 128, 255),
    (0, 255, 128), (128, 255, 0), (255, 64, 0),
]


def _rect(buf, w, x, y, rw, rh, rgb):
    r, g, b = rgb
    row = bytes((r, g, b)) * rw
    n = len(buf)
    for yy in range(y, y + rh):
        s = (yy * w + x) * 3
        if s >= n:
            continue  # fully past the frame: clip, never extend
        e = min(s + rw * 3, n)
        # Slice assignment past len(buf) would EXTEND the bytearray
        # (the F1 bug: builders returned more than w*h*3 bytes and
        # the surplus desynced the jpeg_enc pipe). Clip to the frame.
        buf[s:e] = row[:e - s]


def top_frame(anim, counter):
    """Upright RGB888 top-screen pattern; `counter` rendered in-frame."""
    w, h = SCREENS[0]
    buf = bytearray(w * h * 3)
    for i, rgb in enumerate(TOP_BARS):
        _rect(buf, w, i * 50, 0, 50, 160, rgb)
    _rect(buf, w, anim % w, 0, 6, h, (255, 255, 255))       # sweep
    bx = (anim * 3) % 340
    by = 165 + ((anim // 30) % 31)                          # v1 bounce
    _rect(buf, w, bx, by, 40, 40, (255, 128, 0))            # orange box
    for i in range(16):                                     # counter
        rgb = (0, 255, 0) if (counter >> i) & 1 else (60, 60, 60)
        _rect(buf, w, 10 + i * 22, 215, 16, 16, rgb)
    return bytes(buf)


def bottom_frame(anim, counter):
    """Upright RGB888 bottom-screen pattern; own counter in-frame."""
    w, h = SCREENS[1]
    buf = bytearray(w * h * 3)
    for i, rgb in enumerate(BOT_STRIPES):
        _rect(buf, w, 0, i * 40, w, 40, rgb)
    _rect(buf, w, 0, anim % h, w, 6, (255, 255, 255))       # sweep
    _rect(buf, w, (anim * 5) % 260, (anim * 2) % 160, 40, 40,
          (0, 200, 255))                                    # cyan box
    for x, y, rw, rh in ((0, 0, w, 4), (0, h - 4, w, 4),
                         (0, 0, 4, h), (w - 4, 0, 4, h)):  # yellow border
        _rect(buf, w, x, y, rw, rh, (255, 255, 0))
    for i in range(16):                                     # counter
        rgb = (255, 0, 200) if (counter >> i) & 1 else (20, 20, 80)
        _rect(buf, w, 8 + i * 19, 218, 14, 14, rgb)
    return bytes(buf)


FRAME_BUILDERS = {0: top_frame, 1: bottom_frame}

# --------------------------------------------------------------- encoders

class HelperEncoder:
    """Same-encoder path: the ./jpeg_enc C helper (libjpeg-turbo
    3.1.3 + jpeg_slice_encoder wrapper -- the console's own code
    path). encode() returns JPEG bytes, or None for a dropped frame
    (staging overflow / encode error, PROTOCOL SS3.4)."""

    name = "same-encoder (libjpeg-turbo 3.1.3 via jpeg_slice_encoder)"

    def __init__(self, path):
        self._path = path
        self._lock = threading.Lock()
        self._proc = None
        self._spawn()

    def _spawn(self):
        self._proc = subprocess.Popen(
            [self._path], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def encode(self, w, h, quality, rgb):
        with self._lock:
            if len(rgb) != w * h * 3:
                # Never put a mis-sized frame on the pipe: the helper
                # reads exactly w*h*3 payload bytes, so any surplus or
                # deficit desyncs every following request (F1). Drop
                # the frame, counted, and leave the helper untouched.
                return None
            try:
                self._write_all(struct.pack("<III", w, h, quality) + rgb)
                hdr = self._read(4)
                (n,) = struct.unpack("<I", hdr)
                if n == 0:
                    return None
                if n > MAX_PAYLOAD:
                    raise IOError(f"helper payload {n} > MAX_PAYLOAD")
                return self._read(n)
            except (BrokenPipeError, IOError, OSError):
                # Helper died: restart once; this frame is dropped.
                try:
                    self._spawn()
                except OSError:
                    pass
                return None

    def _write_all(self, data):
        """Write every byte of `data` to the helper's stdin. A buffered
        pipe write may accept only part of the buffer; loop on the
        remainder instead of silently losing it (a lost chunk desyncs
        the helper protocol). A dead helper surfaces as BrokenPipe /
        EOF / no-progress IOError, which encode() turns into a counted
        dropped frame -- never a hang, never a silent desync."""
        view = memoryview(data)
        while view:
            n = self._proc.stdin.write(view)
            if n is None or n <= 0:
                raise IOError("jpeg_enc stdin write made no progress")
            view = view[n:]
        self._proc.stdin.flush()

    def _read(self, n):
        buf = bytearray()
        while len(buf) < n:
            chunk = self._proc.stdout.read(n - len(buf))
            if not chunk:
                raise IOError("jpeg_enc EOF")
            buf += chunk
        return bytes(buf)


class PillowEncoder:
    """Fallback ONLY (helper binary missing): Pillow's encoder.
    Protocol bytes stay exact; the JPEG encoder implementation
    differs from the console's -- see SIM2.md for the caveat."""

    name = "PILLOW FALLBACK (JPEG bytes differ from console encoder)"

    def encode(self, w, h, quality, rgb):
        import io
        from PIL import Image
        img = Image.frombytes("RGB", (w, h), rgb)
        out = io.BytesIO()
        img.save(out, "JPEG", quality=quality, subsampling=2,
                 optimize=False)
        data = out.getvalue()
        return data if len(data) <= MAX_PAYLOAD else None


def make_encoder(here, allow_helper=True, log=print):
    helper = os.path.join(here, "jpeg_enc")
    if allow_helper and os.path.isfile(helper) and os.access(helper, os.X_OK):
        enc = HelperEncoder(helper)
        log(f"[sim2] encoder: {enc.name}")
        return enc
    if allow_helper:
        log("[sim2] WARNING: ./jpeg_enc helper not found -- run "
            "make -C tools jpeg_enc; falling back to Pillow")
    enc = PillowEncoder()
    log(f"[sim2] encoder: {enc.name}")
    return enc

# ------------------------------------------------------------- simulator

class Simulator:
    def __init__(self, args):
        self.args = args
        self.encoder = make_encoder(os.path.dirname(os.path.abspath(__file__)),
                                    allow_helper=not args.no_helper)
        self.boot = time.monotonic()
        # Per-screen state; counters persist across connections (SS2.5).
        self.counter = {0: 0, 1: 0}
        self.drop_before = {0: False, 1: False}
        self.config_changed = {0: True, 1: True}
        self.pending_drops = {0: 0, 1: 0}
        self.half_res = bool(getattr(args, "half_res", False))
        self.anim = 0
        self.lock = threading.Lock()
        # Ladder state (per connection, SS5.5: start at START_RUNG
        # unless --rung overrides for testing).
        self.rung = args.rung
        self.fps_override = args.fps
        self.quality_override = args.quality
        self.bottom_fps_override = args.bottom_fps
        self.active_conn = None
        self.stop_flag = threading.Event()
        self.sent_total = 0

    # -- ladder ------------------------------------------------------
    def ladder(self):
        top_fps, quality, bottom_fps = RUNGS[self.rung]
        if self.fps_override:
            top_fps = self.fps_override
        if self.quality_override:
            quality = self.quality_override
        if self.bottom_fps_override is not None:
            bottom_fps = self.bottom_fps_override
        return top_fps, quality, bottom_fps

    def set_rung(self, rung, log=print):
        rung = max(0, min(len(RUNGS) - 1, rung))
        if rung != self.rung:
            log(f"[sim2] rung R{self.rung} -> R{rung} "
                f"(top_fps, quality, bottom_fps)={RUNGS[rung]}")
            with self.lock:
                # Rung assignment under the lock: capture_and_send
                # snapshots the ladder under the same lock (S6-RACE).
                self.rung = rung
                self.config_changed[0] = True
                self.config_changed[1] = True

    def command(self, line, log=print):
        parts = line.strip().split()
        if not parts:
            return
        cmd = parts[0].lower()
        try:
            if cmd == "rung" and len(parts) == 2:
                self.set_rung(int(parts[1]), log)
            elif cmd == "up":
                self.set_rung(self.rung - 1, log)
            elif cmd == "down":
                self.set_rung(self.rung + 1, log)
            elif cmd in ("half", "scale") and len(parts) == 2 \
                    and parts[1] in ("on", "off", "half", "full"):
                want = parts[1] in ("on", "half")
                if want != self.half_res:
                    with self.lock:
                        # Assignment under the lock: capture_and_send
                        # snapshots half_res under the same lock
                        # (S6-RACE).
                        self.half_res = want
                        self.config_changed[0] = True
                        self.config_changed[1] = True
                    log(f"[sim2] scale -> {'half-res' if want else 'full-res'}")
            elif cmd == "drop" and len(parts) >= 2:
                n = int(parts[1])
                which = parts[2] if len(parts) > 2 else "both"
                targets = {"top": (0,), "bottom": (1,),
                           "both": (0, 1)}[which]
                with self.lock:
                    for s in targets:
                        self.pending_drops[s] += n
                log(f"[sim2] queued drop of next {n} frame(s): {which}")
            else:
                log(f"[sim2] unknown control command: {line.strip()!r}")
        except (ValueError, KeyError) as exc:
            log(f"[sim2] bad control command {line.strip()!r}: {exc}")

    # -- frame capture/encode/send -----------------------------------
    def _tick_ms(self):
        return int((time.monotonic() - self.boot) * 1000) & 0xFFFFFFFF

    def capture_and_send(self, conn, screen):
        """Begin a capture for `screen` (consuming its counter value,
        SS2.5), encode and send it -- or drop it if a forced drop is
        queued / the encode aborts. Returns False if the connection
        died and the session must end."""
        with self.lock:
            counter = self.counter[screen]
            self.counter[screen] = (counter + 1) & 0xFFFFFFFF
            tick = self._tick_ms()
            if self.pending_drops[screen] > 0:
                self.pending_drops[screen] -= 1
                self.drop_before[screen] = True
                return True  # consumed, never sent: a visible gap
            drop_before = self.drop_before[screen]
            # CONFIG_CHANGED is CONSUMED here, atomically with the
            # sample (same pattern as the frame counter, SS2.5): it
            # must not be cleared after the send, because a control
            # command (rung / half on|off) landing during the encode
            # below sets it again for the NEXT frame, and a post-send
            # clear clobbered that set -- the first frame of the new
            # configuration then went out without CONFIG_CHANGED
            # (S6-RACE: lost-update race, 53/300 selftest runs).
            # If the encode aborts, the flag is re-armed below.
            config_changed = self.config_changed[screen]
            self.config_changed[screen] = False
            # The WHOLE configuration for this frame is snapshotted
            # here, atomically with the flag consume: half_res and
            # the ladder quality must come from the same instant as
            # CONFIG_CHANGED. Reading them later (after building the
            # frame) tore frames when a control command landed
            # mid-capture -- e.g. CC sampled pre-change but quality
            # post-change (first q80 frame without CONFIG_CHANGED),
            # or half_res read post-change on a frame whose CC was
            # sampled pre-change (first half-res frame without
            # CONFIG_CHANGED). With the snapshot, a change landing
            # after capture-begin applies wholly to the NEXT frame,
            # which then carries CONFIG_CHANGED (S6-RACE, part 2).
            half = self.half_res
            _fps, quality, _bfps = self.ladder()
        w, h = SCREENS[screen]
        rgb = FRAME_BUILDERS[screen](self.anim, counter)
        if half:
            rgb = downsample2x(rgb, w, h)
            w, h = HALF_SCREENS[screen]
        payload = self.encoder.encode(w, h, quality, rgb)
        if payload is None:
            with self.lock:
                self.drop_before[screen] = True
                if config_changed:
                    # Encode aborted: nothing went on the wire, so
                    # the consumed CONFIG_CHANGED is re-armed for
                    # the next sent frame.
                    self.config_changed[screen] = True
            return True  # SS3.4 abort: no bytes on the wire
        flags = 0
        if drop_before:
            flags |= FLAG_DROP_BEFORE
        if config_changed:
            flags |= FLAG_CONFIG_CHANGED
        if half:
            flags |= FLAG_RES_HALF
        header = HEADER.pack(
            b"WCF2", VERSION, HEADER_LEN, screen, flags, counter,
            0, SLICE_COUNTS[half], quality, 0, w, h, len(payload), tick,
            zlib.crc32(payload) & 0xFFFFFFFF)
        try:
            conn.sendall(header + payload)
        except (socket.timeout, BrokenPipeError, ConnectionResetError,
                OSError):
            return False  # SS5.4: a stalled/dead viewer ends the session
        with self.lock:
            self.drop_before[screen] = False
            # config_changed is NOT cleared here: it was consumed
            # at capture-begin (see above); clearing it here raced
            # with control-thread sets during the encode (S6-RACE).
            self.sent_total += 1
        return True

    def send_stream_end(self, conn):
        """PROTOCOL SS2.4 STREAM_END, as the console module sends on a
        clean stop: top-screen dims, payload_len 0, quality 0, crc 0."""
        with self.lock:
            counter = self.counter[0]
        header = HEADER.pack(
            b"WCF2", VERSION, HEADER_LEN, 0, FLAG_STREAM_END, counter,
            0, SLICE_COUNTS[False], 0, 0, 400, 240, 0, 0, 0)
        try:
            conn.sendall(header)
            return True
        except OSError:
            return False

    def serve_client(self, conn, addr, log=print):
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.settimeout(0.250)  # SS1.4 per-send timeout
        self.rung = self.args.rung  # SS5.5: every connection restarts
        with self.lock:
            self.config_changed = {0: True, 1: True}
        log(f"[sim2] viewer connected {addr[0]}:{addr[1]}; "
            f"starting at rung R{self.rung}")
        sent_at_start = self.sent_total
        top_fps, _q, bottom_fps = self.ladder()
        next_top = time.monotonic()
        next_bottom = next_top
        last_bottom = float("-inf")
        try:
            while not self.stop_flag.is_set():
                if self.args.frames and \
                        self.sent_total - sent_at_start >= self.args.frames:
                    log(f"[sim2] reached --frames {self.args.frames}; "
                        f"sending STREAM_END")
                    self.send_stream_end(conn)
                    break
                top_fps, _q, bottom_fps = self.ladder()
                top_interval = (1000 // top_fps) / 1000.0 if top_fps else 1.0
                now = time.monotonic()
                if now >= next_top:
                    if not self.capture_and_send(conn, 0):
                        break
                    self.anim += 1
                    next_top += top_interval
                    if next_top <= now:  # missed beats skipped (SS5.4)
                        next_top = now
                    continue
                if bottom_fps > 0 and now >= next_bottom \
                        and now - last_bottom >= top_interval \
                        and next_top - now > 0.005:
                    if not self.capture_and_send(conn, 1):
                        break
                    last_bottom = now
                    bot_interval = (1000 // bottom_fps) / 1000.0
                    next_bottom += bot_interval
                    if next_bottom <= now:
                        next_bottom = now
                    continue
                wake = min(next_top, next_bottom if bottom_fps > 0
                           else next_top)
                time.sleep(max(0.001, min(0.01, wake - now)))
        finally:
            try:
                conn.close()
            except OSError:
                pass
            log(f"[sim2] viewer {addr[0]}:{addr[1]} gone; "
                f"frames sent this session: "
                f"{self.sent_total - sent_at_start}")

    # -- discovery (SS6.1) --------------------------------------------
    @staticmethod
    def build_discovery_response(data, data_port):
        """SS6.1: a probe is exactly 9 bytes starting "WCFP?"; the
        response is exactly 12 bytes: "WCFP!" + the 4 nonce bytes
        verbatim + data port u16 LE + version 2. Anything else is not
        a probe and gets no response (None)."""
        if len(data) != 9 or data[:5] != b"WCFP?":
            return None
        return b"WCFP!" + data[5:9] + \
            struct.pack("<H", data_port) + bytes((VERSION,))

    def discovery_loop(self, log=print, sock=None):
        if sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.args.host, self.args.discovery_port))
            sock.settimeout(0.5)
        log(f"[sim2] discovery listening on UDP "
            f"{self.args.host}:{self.args.discovery_port}")
        last_reply = {}  # source IP -> monotonic time (50 ms limit)
        while not self.stop_flag.is_set():
            try:
                data, src = sock.recvfrom(64)
            except socket.timeout:
                continue
            except OSError:
                break
            resp = self.build_discovery_response(data, self.args.port)
            if resp is None:
                continue  # silently discard: the port is not an oracle
            now = time.monotonic()
            if now - last_reply.get(src[0], -1.0) < 0.050:
                continue
            last_reply[src[0]] = now
            assert len(resp) == 12
            try:
                sock.sendto(resp, src)
            except OSError:
                pass
        sock.close()

    # -- control sources ------------------------------------------------
    def ladder_loop(self, log=print):
        interval = self.args.ladder_interval
        direction = 1  # step down first (toward R5), then back up
        while not self.stop_flag.wait(interval):
            nxt = self.rung + direction
            if nxt > len(RUNGS) - 1:
                direction = -1
                nxt = self.rung - 1
            elif nxt < self.args.rung:
                direction = 1
                nxt = self.rung + 1
            self.set_rung(nxt, log)

    def control_file_loop(self, log=print):
        path = self.args.control_file
        last = None
        while not self.stop_flag.wait(0.1):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    content = fh.read()
            except OSError:
                continue
            if content != last:
                if last is not None or content.strip():
                    for line in content.splitlines():
                        self.command(line, log)
                last = content

    def stdin_loop(self, log=print):
        for line in sys.stdin:
            if self.stop_flag.is_set():
                break
            self.command(line, log)

    # -- main serve -----------------------------------------------------
    def serve(self, log=print):
        threads = []
        for target, name in ((self.discovery_loop, "discovery"),):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            threads.append(t)
        if self.args.ladder_interval:
            t = threading.Thread(target=self.ladder_loop, daemon=True)
            t.start()
            threads.append(t)
        if self.args.control_file:
            t = threading.Thread(target=self.control_file_loop,
                                 daemon=True)
            t.start()
            threads.append(t)
        if self.args.stdin_control:
            t = threading.Thread(target=self.stdin_loop, daemon=True)
            t.start()
            threads.append(t)

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.args.host, self.args.port))
        srv.listen(4)
        srv.settimeout(0.5)
        log(f"[sim2] WCF2 data listening on TCP "
            f"{self.args.host}:{self.args.port} (start rung "
            f"R{self.args.rung}, ladder={RUNGS[self.args.rung]})")

        def run_client(conn, addr):
            try:
                self.serve_client(conn, addr, log)
            finally:
                if self.active_conn is conn:
                    self.active_conn = None
                if self.args.frames:
                    self.stop_flag.set()

        try:
            while not self.stop_flag.is_set():
                try:
                    conn, addr = srv.accept()
                except socket.timeout:
                    continue
                if self.active_conn is not None:
                    # SS1.2: one viewer at a time -- a second
                    # connection is accepted and immediately closed;
                    # the active connection is never pre-empted. The
                    # accept loop runs on its own thread so this
                    # happens promptly, mid-stream.
                    conn.close()
                    log(f"[sim2] second viewer {addr[0]}:{addr[1]} "
                        f"accepted and immediately closed (SS1.2)")
                    continue
                self.active_conn = conn
                t = threading.Thread(target=run_client,
                                     args=(conn, addr), daemon=True)
                t.start()
                threads.append(t)
        finally:
            self.stop_flag.set()
            srv.close()
        return self.sent_total


# ------------------------------------------------------------------- cli

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="PC-side fake 3DS console speaking WCF2 "
                    "(TCP 39733, discovery UDP 39734).")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=DATA_PORT,
                    help=f"TCP data port (default {DATA_PORT})")
    ap.add_argument("--discovery-port", type=int, default=DISCOVERY_PORT,
                    help=f"UDP discovery port (default {DISCOVERY_PORT})")
    ap.add_argument("--rung", type=int, default=START_RUNG,
                    help="starting rung 0..5 (default 2, per SS5.5)")
    ap.add_argument("--fps", type=float, default=0,
                    help="override the rung's top fps (0 = use rung)")
    ap.add_argument("--quality", type=int, default=0,
                    help="override the rung's JPEG quality (0 = use rung)")
    ap.add_argument("--bottom-fps", type=float, default=None,
                    help="override the rung's bottom fps")
    ap.add_argument("--frames", type=int, default=0,
                    help="stop after N frames sent to a viewer "
                         "(default 0 = serve until interrupted)")
    ap.add_argument("--ladder-interval", type=float, default=0,
                    help="ladder simulation: step a rung every S "
                         "seconds, down to R5 then back up (0 = off)")
    ap.add_argument("--control-file",
                    help="file polled for ladder/drop commands "
                         "(see module docstring)")
    ap.add_argument("--stdin-control", action="store_true",
                    help="also accept ladder/drop commands on stdin")
    ap.add_argument("--no-helper", action="store_true",
                    help="force the Pillow fallback encoder")
    ap.add_argument("--half-res", action="store_true",
                    help="emit half-res frames (200x120 top / 160x120 "
                         "bottom, RES_HALF set, slice_count 4) per "
                         "PROTOCOL-AMENDMENT-HALFRES.md S4; control "
                         "commands 'half on|off' toggle at runtime")
    args = ap.parse_args(argv)
    if not 0 <= args.rung < len(RUNGS):
        ap.error("--rung must be 0..5")
    sim = Simulator(args)
    try:
        sim.serve()
    except KeyboardInterrupt:
        print("[sim2] stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
