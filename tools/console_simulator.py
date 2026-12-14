#!/usr/bin/env python3
"""console_simulator.py -- PC-side fake 3DS console speaking WCF1.

Python 3 standard library ONLY. No pip, no third-party imports.

Purpose: prove everything downstream of the framebuffer capture hook --
the real spike viewer's connection, unicast --probe discovery, protocol
parsing, rotation/colour conversion and display -- on a PC, before any
console is involved. On test day the only unproven link should be the
capture hook itself; this simulator is how the rest gets pre-proven.

Protocol WCF1 -- matched exactly to the spike lane's implementation
(~/workspace/3ds-capture/spike/pc_viewer.py and spike/source/main.c,
read 2026-12-11):

  * TCP server, port 39733.
  * Each frame: a 20-byte little-endian header followed by the raw payload.
      struct "<4sIIII":  magic b"WCF1", u32 width, u32 height,
                         u32 format, u32 payload_len
  * width = 400, height = 240 (top screen), format = 1 (BGR8-rotated),
    payload_len = 400 * 240 * 3 = 288000.
  * Payload layout (the framebuffer's native, rotated layout): screen
    pixel (x, y), x 0..399 left->right, y 0..239 top->bottom, lives at
    byte offset ((x * height) + (height - 1 - y)) * 3, bytes [B, G, R].

The viewer's unicast --probe discovery is just TCP connect attempts on
port 39733 across the local /24, so a simulator listening on 39733 is
discoverable by the unmodified viewer exactly as hardware would be:
    python3 console_simulator.py            # in one terminal
    python3 ../spike/pc_viewer.py --probe    # in another
    python3 ../spike/pc_viewer.py 127.0.0.1  # or connect directly

Synthetic frames mirror the spike console app's own test pattern
(spike/source/main.c draw_pattern), generated directly in the rotated
BGR8 payload layout:
  * 8 vertical colour bars (top 160 rows),
  * a sweeping vertical white bar at x = frame % 400,
  * a bouncing orange box,
  * a frame counter as 16 block bits along the bottom (y 215..230,
    block i at x 10 + i*22, 16x16, green when bit i of the counter is
    set, dark grey when clear) -- LSB left, exactly as on console.
A raw-socket client (see --selftest) can therefore decode the counter
out of the payload and verify that it advances by 1 each frame.

Usage:
    python3 console_simulator.py [--host 0.0.0.0] [--port 39733]
                                 [--fps 10] [--frames N]
    python3 console_simulator.py --selftest

--frames N stops after N frames have been sent to a client (default:
serve until interrupted / the client disconnects, then keep listening).
"""

import argparse
import socket
import struct
import sys
import threading
import time

PORT = 39733
WIDTH, HEIGHT, FORMAT = 400, 240, 1
PAYLOAD_LEN = WIDTH * HEIGHT * 3  # 288000
HEADER = struct.Struct("<4sIIII")
MAGIC = b"WCF1"

BARS = [
    (255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0),
    (255, 0, 255), (255, 0, 0), (0, 0, 255), (0, 0, 0),
]  # (R, G, B), same order as spike/source/main.c


# ---------------------------------------------------------------- frames

def _px(buf, x, y, r, g, b):
    """Write one screen pixel into the rotated BGR8 payload layout."""
    if 0 <= x < WIDTH and 0 <= y < HEIGHT:
        s = ((x * HEIGHT) + (HEIGHT - 1 - y)) * 3
        buf[s], buf[s + 1], buf[s + 2] = b, g, r


def _rect(buf, x, y, w, h, r, g, b):
    for yy in range(y, y + h):
        for xx in range(x, x + w):
            _px(buf, xx, yy, r, g, b)


def synthetic_payload(frame):
    """One animated frame in the native rotated BGR8 layout.

    Mirrors draw_pattern() in spike/source/main.c so a frame from this
    simulator and a frame from the real spike app are indistinguishable
    in shape to the viewer -- including the 16-bit bottom counter.
    """
    buf = bytearray(PAYLOAD_LEN)
    for i, (r, g, b) in enumerate(BARS):
        _rect(buf, i * 50, 0, 50, 160, r, g, b)
    _rect(buf, frame % WIDTH, 0, 6, HEIGHT, 255, 255, 255)  # sweep bar
    bx = (frame * 3) % 340
    by = 165 + ((frame // 30) % 31)  # simple deterministic bounce range
    _rect(buf, bx, by, 40, 40, 255, 128, 0)  # orange box
    for i in range(16):  # frame counter, 16 block bits, LSB left
        if (frame >> i) & 1:
            _rect(buf, 10 + i * 22, 215, 16, 16, 0, 255, 0)
        else:
            _rect(buf, 10 + i * 22, 215, 16, 16, 60, 60, 60)
    return bytes(buf)


def decode_frame_counter(payload):
    """Decode the 16-bit counter from a payload's bottom block bits.

    Samples the centre of each counter block in screen space (through
    the rotated layout) and treats a bright green centre as a set bit.
    Returns the counter value, or None if the payload is the wrong size.
    """
    if len(payload) != PAYLOAD_LEN:
        return None
    value = 0
    for i in range(16):
        x, y = 10 + i * 22 + 8, 215 + 8  # centre of block i
        s = ((x * HEIGHT) + (HEIGHT - 1 - y)) * 3
        _b, g, _r = payload[s], payload[s + 1], payload[s + 2]
        if g > 128:
            value |= 1 << i
    return value


def pack_frame(frame):
    return HEADER.pack(MAGIC, WIDTH, HEIGHT, FORMAT, PAYLOAD_LEN) \
        + synthetic_payload(frame)


# ---------------------------------------------------------------- server

def serve(host, port, fps, max_frames=0, log=print):
    """Listen on (host, port) and stream WCF1 frames to each client.

    One client at a time (same as the console server); on disconnect,
    return to accept(). Returns the total number of frames sent.
    Raises KeyboardInterrupt through to the caller for a clean stop.
    """
    interval = 1.0 / fps if fps > 0 else 0.0
    total_sent = 0
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(1)
    log(f"[sim] listening on {host}:{port} "
        f"(WCF1 {WIDTH}x{HEIGHT} fmt={FORMAT} payload={PAYLOAD_LEN}, "
        f"target {fps:g} fps)")
    try:
        while True:
            conn, addr = srv.accept()
            log(f"[sim] connection from {addr[0]}:{addr[1]}")
            sent = 0
            frame = 0
            try:
                while True:
                    start = time.monotonic()
                    conn.sendall(pack_frame(frame))
                    sent += 1
                    total_sent += 1
                    frame += 1
                    if max_frames and sent >= max_frames:
                        log(f"[sim] reached --frames {max_frames}; "
                            f"closing client {addr[0]}:{addr[1]}")
                        break
                    delay = interval - (time.monotonic() - start)
                    if delay > 0:
                        time.sleep(delay)
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                log(f"[sim] client {addr[0]}:{addr[1]} disconnected "
                    f"after {sent} frames ({exc.__class__.__name__})")
            finally:
                try:
                    conn.close()
                except OSError:
                    pass
            log(f"[sim] frames sent to {addr[0]}:{addr[1]}: {sent} "
                f"(total {total_sent})")
            if max_frames:
                break
    finally:
        srv.close()
    return total_sent


# -------------------------------------------------------------- selftest

def _recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("peer closed")
        buf += chunk
    return bytes(buf)


def _read_frame(sock):
    magic, w, h, fmt, plen = HEADER.unpack(_recv_exact(sock, HEADER.size))
    if magic != MAGIC:
        raise ValueError(f"bad magic {magic!r}")
    return w, h, fmt, _recv_exact(sock, plen)


def selftest(n_frames=12):
    """Start the simulator on localhost, read frames back raw, verify.

    Checks, per frame: magic, width, height, format, payload length;
    and across frames: the payload-decoded frame counter advances by
    exactly 1 each frame. Prints PASS/FAIL and returns 0/1.
    """
    errors = []
    # Ephemeral port for the selftest's own server instance so it never
    # collides with a simulator/viewer already using 39733; the serving
    # code path is identical, only the bound port differs.
    holder = {}

    def run_server():
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        holder["port"] = srv.getsockname()[1]
        holder["ready"].set()
        conn, _addr = srv.accept()
        try:
            for f in range(n_frames):
                conn.sendall(pack_frame(f))
        finally:
            conn.close()
            srv.close()

    holder["ready"] = threading.Event()
    thread = threading.Thread(target=run_server, daemon=True)
    thread.start()
    if not holder["ready"].wait(timeout=5):
        print("FAIL selftest: simulator thread did not start listening")
        return 1

    counters = []
    try:
        cli = socket.create_connection(("127.0.0.1", holder["port"]),
                                       timeout=10)
        try:
            for i in range(n_frames):
                w, h, fmt, payload = _read_frame(cli)
                if (w, h, fmt, len(payload)) != (WIDTH, HEIGHT, FORMAT,
                                                 PAYLOAD_LEN):
                    errors.append(
                        f"frame {i}: header/payload mismatch "
                        f"w={w} h={h} fmt={fmt} payload_len={len(payload)} "
                        f"(expected {WIDTH}x{HEIGHT} fmt={FORMAT} "
                        f"payload={PAYLOAD_LEN})")
                counters.append(decode_frame_counter(payload))
        finally:
            cli.close()
    except Exception as exc:  # noqa: BLE001 - selftest reports any failure
        errors.append(f"client read failed: {exc!r}")
    thread.join(timeout=5)

    for i, value in enumerate(counters):
        if value is None:
            errors.append(f"frame {i}: counter could not be decoded")
        elif i and counters[i - 1] is not None \
                and value != (counters[i - 1] + 1) % 65536:
            errors.append(
                f"frame counter did not advance by 1: "
                f"frame {i - 1}={counters[i - 1]} frame {i}={value}")

    if errors:
        for err in errors:
            print(f"FAIL selftest: {err}")
        print(f"FAIL selftest frames_read={len(counters)} "
              f"counters={counters}")
        return 1
    print(f"PASS selftest frames={n_frames} dims={WIDTH}x{HEIGHT} "
          f"fmt={FORMAT} payload={PAYLOAD_LEN} "
          f"counters={counters[0]}..{counters[-1]} advancing_by=1")
    return 0


# ------------------------------------------------------------------- cli

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="PC-side fake 3DS console speaking WCF1 (port 39733).")
    ap.add_argument("--host", default="0.0.0.0",
                    help="bind address (default 0.0.0.0, all interfaces "
                         "so the viewer's --probe sweep can find it)")
    ap.add_argument("--port", type=int, default=PORT,
                    help=f"TCP port (default {PORT})")
    ap.add_argument("--fps", type=float, default=10.0,
                    help="target frames per second (default 10)")
    ap.add_argument("--frames", type=int, default=0,
                    help="stop after sending N frames to a client "
                         "(default 0 = serve until interrupted)")
    ap.add_argument("--selftest", action="store_true",
                    help="run the localhost self-test and exit")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if args.fps <= 0:
        ap.error("--fps must be > 0")
    try:
        serve(args.host, args.port, args.fps, max_frames=args.frames)
    except KeyboardInterrupt:
        print("[sim] stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
