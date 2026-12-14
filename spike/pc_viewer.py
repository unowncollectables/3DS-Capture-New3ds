#!/usr/bin/env python3
"""witnesscast-spike PC viewer -- Python 3 standard library ONLY.
Protocol WCF1 (port 39733): 20-byte LE header: magic 'WCF1', u32 width,
u32 height, u32 format (1 = BGR8-rotated), u32 payload_len; then payload.
3DS transform (inverse of main.c): screen (x,y) is at payload offset
((x*height) + (height-1-y))*3, bytes [B,G,R].
Usage: pc_viewer.py <console-ip> | --probe | --selftest
"""
import socket, struct, sys, threading, time, zlib

PORT, W, H, FMT = 39733, 400, 240, 1
PAYLOAD = W * H * 3

def recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk: raise ConnectionError("peer closed")
        buf += chunk
    return bytes(buf)

def read_frame(sock):
    hdr = recv_exact(sock, 20)
    magic, w, h, fmt, plen = struct.unpack("<4sIIII", hdr)
    if magic != b"WCF1": raise ValueError(f"bad magic {magic!r}")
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
    """Unicast-probe the local /24(s) on PORT; return first IP answering WCF1-ish (open TCP)."""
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
    import tkinter as tk
    sock = socket.create_connection((ip, PORT), timeout=10)
    root = tk.Tk(); root.title("witnesscast-spike viewer")
    img = tk.PhotoImage(width=W*2, height=H*2)
    lbl = tk.Label(root, image=img); lbl.pack()
    state = {"n": 0, "t": time.time()}
    # PhotoImage loads a whole PPM via data= (it accepts P6 PPM bytes):
    def loop2():
        try:
            w, h, fmt, payload = read_frame(sock)
            new = tk.PhotoImage(data=rgb_to_ppm(payload_to_rgb(w, h, payload), w, h))
            lbl.configure(image=new); lbl.image = new
            state["n"] += 1
            now = time.time()
            if now - state["t"] >= 1.0:
                root.title(f"witnesscast-spike {ip} -- {state['n']/(now-state['t']):.1f} fps")
                state["n"], state["t"] = 0, now
        except Exception as e:
            root.title(f"witnesscast-spike -- disconnected ({e})"); return
        root.after(1, loop2)
    root.after(1, loop2); root.mainloop()

# ---------------- selftest: synthetic WCF1 server on localhost ----------------
def synthetic_payload(frame):
    """Build a payload in the 3DS's rotated BGR8 layout with a moving bar."""
    buf = bytearray(PAYLOAD)
    bars = [(255,255,255),(255,255,0),(0,255,255),(0,255,0),(255,0,255),(255,0,0),(0,0,255),(0,0,0)]
    for x in range(W):
        r, g, b = bars[min(x // 50, 7)] if x % W < 400 else (0,0,0)
        if x == frame % W: r, g, b = 255, 255, 255
        for y in range(160):
            s = (x * H + (H - 1 - y)) * 3
            buf[s], buf[s+1], buf[s+2] = b, g, r
    return bytes(buf)

def selftest():
    srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0)); srv.listen(1); port = srv.getsockname()[1]
    def serve():
        conn, _ = srv.accept()
        for f in range(30):
            conn.sendall(struct.pack("<4sIIII", b"WCF1", W, H, FMT, PAYLOAD) + synthetic_payload(f))
        conn.close(); srv.close()
    threading.Thread(target=serve, daemon=True).start()
    cli = socket.create_connection(("127.0.0.1", port), timeout=5)
    last = None
    for _ in range(30):
        w, h, fmt, payload = read_frame(cli)
        assert (w, h, fmt, len(payload)) == (W, H, FMT, PAYLOAD), (w, h, fmt, len(payload))
        last = payload_to_rgb(w, h, payload)
    cli.close()
    import os
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "build-out", "selftest-frame.ppm")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, "wb").write(b"P6\n%d %d\n255\n" % (W, H) + last)
    print(f"PASS selftest frames=30 dims={W}x{H} fmt={FMT} payload={PAYLOAD} "
          f"rgb_checksum_crc32={zlib.crc32(last):08x} artifact={out}")
    return 0

if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "--selftest": sys.exit(selftest())
    elif a and a[0] == "--probe":
        ip = probe(); print(ip or "not found"); sys.exit(0 if ip else 1)
    elif a: view(a[0])
    else: print(__doc__); sys.exit(2)
