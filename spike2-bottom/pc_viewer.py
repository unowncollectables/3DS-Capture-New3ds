#!/usr/bin/env python3
"""witnesscast-spike2-bottom PC viewer -- Python 3 standard library ONLY.

Protocol WCF2 (port 39733): the Spike #1 WCF1 20-byte LE header is kept
verbatim (magic 'WCF1', u32 width, u32 height, u32 format, u32 payload_len)
and frames ALTERNATE between the two screens on one connection:
  format=1: TOP    400x240, BGR8-rotated, payload 288000 (== Spike #1 WCF1)
  format=2: BOTTOM 320x240, BGR8-rotated, payload 230400
A WCF1 top-only stream (Spike #1 app / console_simulator.py) is therefore
still readable by this viewer: every frame is simply a format=1 frame.
3DS transform (inverse of main.c, both screens): screen (x,y) is at payload
offset ((x*height) + (height-1-y))*3, bytes [B,G,R].
Usage: pc_viewer.py <console-ip> | --probe | --selftest
"""
import socket, struct, sys, threading, time, zlib

PORT = 39733
# format code -> (name, width, height)
SCREENS = {1: ("top", 400, 240), 2: ("bottom", 320, 240)}
TOP_W, TOP_H = 400, 240
BOT_W, BOT_H = 320, 240
TOP_PAYLOAD = TOP_W * TOP_H * 3   # 288000
BOT_PAYLOAD = BOT_W * BOT_H * 3   # 230400

def recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk: raise ConnectionError("peer closed")
        buf += chunk
    return bytes(buf)

def read_frame(sock):
    """Read one frame; validate it against the format code's screen spec."""
    hdr = recv_exact(sock, 20)
    magic, w, h, fmt, plen = struct.unpack("<4sIIII", hdr)
    if magic != b"WCF1": raise ValueError(f"bad magic {magic!r}")
    if fmt not in SCREENS: raise ValueError(f"unknown format/screen code {fmt}")
    name, ew, eh = SCREENS[fmt]
    if (w, h, plen) != (ew, eh, ew * eh * 3):
        raise ValueError(f"{name} frame header mismatch: {w}x{h} plen={plen}, "
                         f"expected {ew}x{eh} plen={ew*eh*3}")
    return w, h, fmt, recv_exact(sock, plen)

def payload_to_rgb(w, h, payload):
    """Rotated BGR8 -> upright RGB bytes (w*h*3), inverse of main.c px()."""
    out = bytearray(w * h * 3)
    for x in range(w):
        for y in range(h):
            s = (x * h + (h - 1 - y)) * 3
            d = (y * w + x) * 3
            out[d], out[d+1], out[d+2] = payload[s+2], payload[s+1], payload[s]
    return bytes(out)

def rgb_to_ppm(rgb, w, h, scale=2):
    """P6 PPM, nearest-neighbour x`scale` by pixel duplication."""
    if scale == 1: return b"P6\n%d %d\n255\n" % (w, h) + rgb
    sw, sh = w * scale, h * scale
    rows = []
    for y in range(h):
        row = bytearray()
        for x in range(w):
            i = (y * w + x) * 3; row += rgb[i:i+3] * scale
        rows.append(bytes(row))
    return b"P6\n%d %d\n255\n" % (sw, sh) + b"".join(r * scale for r in rows)

def probe():
    """Unicast-probe the local /24(s) on PORT; return first IP answering (open TCP)."""
    import ipaddress
    local = socket.gethostbyname(socket.gethostname())
    nets = {str(ipaddress.ip_network(local + "/24", strict=False).network_address)}
    found = []
    def try_host(ip):
        try:
            with socket.create_connection((ip, PORT), timeout=0.35): found.append(ip)
        except OSError: pass
    for base in nets:
        threads = [threading.Thread(target=try_host, args=(str(ipaddress.ip_address(base) + i),)) for i in range(1, 255)]
        [t.start() for t in threads]; [t.join() for t in threads]
    return found[0] if found else None

def view(ip):
    """Show BOTH screens stacked: top (x2) above bottom (x2)."""
    import tkinter as tk
    sock = socket.create_connection((ip, PORT), timeout=10)
    root = tk.Tk(); root.title("witnesscast-spike2-bottom viewer")
    labels, images = {}, {}
    for fmt in (1, 2):
        name, w, h = SCREENS[fmt]
        img = tk.PhotoImage(width=w*2, height=h*2)
        lbl = tk.Label(root, image=img, text=name, compound="top")
        lbl.pack()
        labels[fmt], images[fmt] = lbl, img
    state = {"top": 0, "bottom": 0, "t": time.time()}
    def loop2():
        try:
            w, h, fmt, payload = read_frame(sock)
            name = SCREENS[fmt][0]
            new = tk.PhotoImage(data=rgb_to_ppm(payload_to_rgb(w, h, payload), w, h))
            labels[fmt].configure(image=new); labels[fmt].image = new
            state[name] += 1
            now = time.time()
            if now - state["t"] >= 1.0:
                dt = now - state["t"]
                root.title(f"witnesscast-spike2 {ip} -- top {state['top']/dt:.1f} fps, "
                           f"bottom {state['bottom']/dt:.1f} fps")
                state["top"], state["bottom"], state["t"] = 0, 0, now
        except Exception as e:
            root.title(f"witnesscast-spike2 -- disconnected ({e})"); return
        root.after(1, loop2)
    root.after(1, loop2); root.mainloop()

# ------------- synthetic payloads (mirror main.c draw_top/draw_bottom) -------------
def _put(buf, w, h, x, y, r, g, b):
    if 0 <= x < w and 0 <= y < h:
        s = (x * h + (h - 1 - y)) * 3
        buf[s], buf[s+1], buf[s+2] = b, g, r

def _rect(buf, w, h, x, y, rw, rh, r, g, b):
    for yy in range(y, y + rh):
        for xx in range(x, x + rw):
            _put(buf, w, h, xx, yy, r, g, b)

def synthetic_top_payload(seq):
    """Top pattern in rotated BGR8 layout; counter blocks carry `seq`."""
    buf = bytearray(TOP_PAYLOAD)
    bars = [(255,255,255),(255,255,0),(0,255,255),(0,255,0),(255,0,255),(255,0,0),(0,0,255),(0,0,0)]
    for i, (r, g, b) in enumerate(bars):
        _rect(buf, TOP_W, TOP_H, i * 50, 0, 50, 160, r, g, b)
    _rect(buf, TOP_W, TOP_H, seq % TOP_W, 0, 6, TOP_H, 255, 255, 255)
    _rect(buf, TOP_W, TOP_H, (seq * 3) % 340, 180, 40, 40, 255, 128, 0)
    for i in range(16):
        c = (0, 255, 0) if (seq >> i) & 1 else (60, 60, 60)
        _rect(buf, TOP_W, TOP_H, 10 + i * 22, 215, 16, 16, *c)
    return bytes(buf)

def synthetic_bottom_payload(seq):
    """Bottom pattern in rotated BGR8 layout; counter blocks carry `seq`."""
    buf = bytearray(BOT_PAYLOAD)
    stripes = [(128,0,255),(255,0,128),(0,128,255),(0,255,128),(128,255,0),(255,64,0)]
    for i, (r, g, b) in enumerate(stripes):
        _rect(buf, BOT_W, BOT_H, 0, i * 40, BOT_W, 40, r, g, b)
    _rect(buf, BOT_W, BOT_H, 0, seq % BOT_H, BOT_W, 6, 255, 255, 255)
    _rect(buf, BOT_W, BOT_H, (seq * 5) % 260, (seq * 2) % 160, 40, 40, 0, 200, 255)
    for (x, y, rw, rh) in ((0, 0, BOT_W, 4), (0, BOT_H-4, BOT_W, 4), (0, 0, 4, BOT_H), (BOT_W-4, 0, 4, BOT_H)):
        _rect(buf, BOT_W, BOT_H, x, y, rw, rh, 255, 255, 0)
    for i in range(16):
        c = (255, 0, 200) if (seq >> i) & 1 else (20, 20, 80)
        _rect(buf, BOT_W, BOT_H, 8 + i * 19, 218, 14, 14, *c)
    return bytes(buf)

def decode_counter(fmt, payload):
    """Decode a screen's 16-bit counter from its payload block bits."""
    if fmt == 1:
        w, h, geom, key = TOP_W, TOP_H, (10, 22, 215, 16), 1  # sample G channel
    else:
        w, h, geom, key = BOT_W, BOT_H, (8, 19, 218, 14), 2   # sample R channel
    x0, pitch, y0, size = geom
    value = 0
    for i in range(16):
        x, y = x0 + i * pitch + size // 2, y0 + size // 2
        s = (x * h + (h - 1 - y)) * 3
        b, g, r = payload[s], payload[s+1], payload[s+2]
        if (g if key == 1 else r) > 128:
            value |= 1 << i
    return value

# ---------------- selftest: synthetic WCF2 server on localhost ----------------
def selftest(pairs=15):
    """Serve `pairs` alternating top/bottom frame pairs; read them back with
    the real read_frame/payload_to_rgb path and verify: alternation order,
    per-screen dims/fmt/payload, per-screen counters advancing by exactly 1,
    and spot pixels of each screen's distinct pattern."""
    total = pairs * 2
    srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0)); srv.listen(1); port = srv.getsockname()[1]
    def serve():
        conn, _ = srv.accept()
        seq = {1: 0, 2: 0}
        for n in range(total):
            fmt = 1 if n % 2 == 0 else 2
            name, w, h = SCREENS[fmt]
            payload = synthetic_top_payload(seq[fmt]) if fmt == 1 else synthetic_bottom_payload(seq[fmt])
            conn.sendall(struct.pack("<4sIIII", b"WCF1", w, h, fmt, len(payload)) + payload)
            seq[fmt] += 1
        conn.close(); srv.close()
    threading.Thread(target=serve, daemon=True).start()
    cli = socket.create_connection(("127.0.0.1", port), timeout=5)
    counts = {1: 0, 2: 0}; counters = {1: [], 2: []}; last_rgb = {}
    for n in range(total):
        w, h, fmt, payload = read_frame(cli)
        assert fmt == (1 if n % 2 == 0 else 2), f"frame {n}: alternation broken, fmt={fmt}"
        counts[fmt] += 1
        counters[fmt].append(decode_counter(fmt, payload))
        last_rgb[fmt] = payload_to_rgb(w, h, payload)
    cli.close()
    for fmt in (1, 2):
        assert counts[fmt] == pairs, (fmt, counts)
        assert counters[fmt] == list(range(pairs)), (fmt, counters[fmt])
    # Spot pixels on the last frames (upright RGB): top bar 2 = yellow;
    # bottom stripe 1 = pink-ish (255,0,128) away from sweep/box/border.
    top = last_rgb[1]; bot = last_rgb[2]
    def px(rgb, w, x, y):
        i = (y * w + x) * 3; return tuple(rgb[i:i+3])
    assert px(top, TOP_W, 60, 10) == (255, 255, 0), px(top, TOP_W, 60, 10)
    assert px(bot, BOT_W, 160, 60) == (255, 0, 128), px(bot, BOT_W, 160, 60)
    assert px(bot, BOT_W, 2, 120) == (255, 255, 0), px(bot, BOT_W, 2, 120)  # yellow border
    import os
    outdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "build-out")
    os.makedirs(outdir, exist_ok=True)
    top_ppm = os.path.join(outdir, "selftest-top.ppm")
    bot_ppm = os.path.join(outdir, "selftest-bottom.ppm")
    open(top_ppm, "wb").write(b"P6\n%d %d\n255\n" % (TOP_W, TOP_H) + top)
    open(bot_ppm, "wb").write(b"P6\n%d %d\n255\n" % (BOT_W, BOT_H) + bot)
    # Spike #1 artifact name kept for the top screen:
    open(os.path.join(outdir, "selftest-frame.ppm"), "wb").write(b"P6\n%d %d\n255\n" % (TOP_W, TOP_H) + top)
    print(f"PASS selftest frames={total} top={counts[1]}x({TOP_W}x{TOP_H} fmt=1 payload={TOP_PAYLOAD}) "
          f"bottom={counts[2]}x({BOT_W}x{BOT_H} fmt=2 payload={BOT_PAYLOAD}) "
          f"alternation=top,bottom counters_top=0..{pairs-1} counters_bottom=0..{pairs-1} advancing_by=1 "
          f"top_crc32={zlib.crc32(top):08x} bottom_crc32={zlib.crc32(bot):08x} "
          f"artifacts={top_ppm},{bot_ppm}")
    return 0

if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "--selftest": sys.exit(selftest())
    elif a and a[0] == "--probe":
        ip = probe(); print(ip or "not found"); sys.exit(0 if ip else 1)
    elif a: view(a[0])
    else: print(__doc__); sys.exit(2)
