#!/usr/bin/env python3
"""witnesscast-spike2-full PC viewer -- WCF2 (PROTOCOL.md, normative).

Data: TCP 39733, 32-byte header + one complete baseline JPEG per frame
per screen. Wire image is already UPRIGHT RGB-origin (console did the
de-rotation / BGR->RGB conversion); the viewer decodes JPEG with Pillow
(allowed for this standalone viewer) and displays it as-is -- no
rotation, no channel swap (PROTOCOL S4).

Discovery: UDP 39734 probe "WCFP?" + 4-byte nonce -> response "WCFP!" +
nonce echo + u16 LE TCP port + u8 version (== 2).

Validation (PROTOCOL S2.6, in order): magic, version, header_len,
screen/dims, slice_index==0, colour_format==0, payload_len bounds /
STREAM_END rule. A header-rule failure = desync: close the connection.
A CRC mismatch only: discard that frame, count it corrupt, continue
(framing stays intact). A JPEG decode failure likewise discards+counts.

Usage: pc_viewer.py <console-ip> [--port N] [--scale 1|2|3] [--no-probe]
       pc_viewer.py --probe <console-ip> | --selftest      (see --help)
"""
import io, os, socket, struct, sys, threading, time, zlib

try:
    from PIL import Image
except ImportError:
    Image = None

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from viewer_extras import (MjpegHub, Recorder, help_text,  # noqa: E402
                           load_settings, save_settings, settings_path)

TCP_PORT = 39733
UDP_PORT = 39734
MAX_PAYLOAD = 163840
HDR = struct.Struct("<4sBBBBIBBBBHHIII")  # 32 bytes, PROTOCOL S2.3
assert HDR.size == 32
SCREENS = {0: ("top", 400, 240), 1: ("bottom", 320, 240)}
# Half-res amendment (PROTOCOL-AMENDMENT-HALFRES.md S4): the only other
# legal (screen, w, h) triples; scale is derived from w/h and RES_HALF
# (flags bit 3) MUST be set iff the frame is half-res.
HALF_SCREENS = {0: ("top", 200, 120), 1: ("bottom", 160, 120)}
FLAG_DROP_BEFORE, FLAG_CONFIG_CHANGED, FLAG_STREAM_END = 1, 2, 4
FLAG_RES_HALF = 8
QUALITY = 70

def is_half_res(screen_id, w, h):
    return (w, h) == HALF_SCREENS[screen_id][1:]

def resolution_label(screen_id, w, h):
    """Honest UI label (amendment S7.2): a half-res frame is NEVER
    presented as native; it is named with its true size and the
    native display size it is upscaled to."""
    name, nw, nh = SCREENS[screen_id]
    if is_half_res(screen_id, w, h):
        return f"{name} {w}x{h} half-res (upscaled to {nw}x{nh})"
    return f"{name} {w}x{h} native"

def upscale_to_display(rgb, screen_id, w, h):
    """Display-only upscale of a half-res frame to the screen's native
    display size with BILINEAR interpolation (amendment S7.1); full-res
    frames pass through unchanged. Returns (rgb, w, h) for display.
    The decoded frame itself is never altered or re-encoded."""
    if not is_half_res(screen_id, w, h):
        return rgb, w, h
    if Image is None: raise RuntimeError("Pillow required for the WCF2 viewer")
    name, nw, nh = SCREENS[screen_id]
    img = Image.frombytes("RGB", (w, h), rgb).resize((nw, nh), Image.BILINEAR)
    return img.tobytes(), nw, nh

class DesyncError(ValueError):
    """Header validation rules 1-6 failed: stream is desynchronised (S2.6)."""

def crc32(b):
    return zlib.crc32(b) & 0xFFFFFFFF

def build_header(screen_id, counter, payload, tick_ms=0, flags=0, quality=QUALITY,
                 dims=None):
    if dims is None:
        name, w, h = SCREENS[screen_id]
    else:
        w, h = dims
        if is_half_res(screen_id, w, h): flags |= FLAG_RES_HALF
    slice_count = 4 if is_half_res(screen_id, w, h) else 8
    return HDR.pack(b"WCF2", 2, 32, screen_id, flags, counter,
                    0, slice_count, quality, 0, w, h, len(payload), tick_ms, crc32(payload))

def parse_header(hdr_bytes):
    (magic, version, header_len, screen_id, flags, counter, slice_index,
     slice_count, quality, colour_format, w, h, payload_len, tick_ms,
     payload_crc) = HDR.unpack(hdr_bytes)
    if magic != b"WCF2": raise DesyncError(f"bad magic {magic!r}")
    if version != 2: raise DesyncError(f"bad version {version}")
    if header_len != 32: raise DesyncError(f"bad header_len {header_len}")
    if screen_id not in SCREENS: raise DesyncError(f"bad screen_id {screen_id}")
    name, ew, eh = SCREENS[screen_id]
    legal = [(ew, eh), HALF_SCREENS[screen_id][1:]]
    if (w, h) not in legal: raise DesyncError(f"{name} dims {w}x{h} not in legal {legal}")
    half = is_half_res(screen_id, w, h)
    if bool(flags & FLAG_RES_HALF) != half:
        raise DesyncError(f"RES_HALF flag inconsistent with dims {w}x{h}")
    exp_slices = 4 if half else 8
    if slice_count != exp_slices:
        raise DesyncError(f"slice_count {slice_count} != {exp_slices} for {w}x{h}")
    if slice_index != 0: raise DesyncError(f"slice_index {slice_index} != 0")
    if colour_format != 0: raise DesyncError(f"colour_format {colour_format} != 0")
    if payload_len > MAX_PAYLOAD: raise DesyncError(f"payload_len {payload_len} > {MAX_PAYLOAD}")
    if payload_len == 0 and not (flags & FLAG_STREAM_END):
        raise DesyncError("payload_len==0 without STREAM_END")
    return dict(screen_id=screen_id, screen=name, flags=flags, counter=counter,
                slice_count=slice_count, quality=quality, width=w, height=h,
                half_res=half, resolution_label=resolution_label(screen_id, w, h),
                payload_len=payload_len, tick_ms=tick_ms, payload_crc=payload_crc)

def recv_exact(sock, n, stop=None, idle_ok=False):
    """Read exactly n bytes. With a socket timeout set, a timeout that
    hits BEFORE the first byte of an `idle_ok` read propagates as
    socket.timeout (nothing consumed, safe to retry); a timeout in the
    middle of a read keeps waiting, because abandoning a half-read
    packet would desynchronise the stream. `stop` (a threading.Event)
    ends the wait."""
    buf = bytearray()
    while len(buf) < n:
        try:
            chunk = sock.recv(n - len(buf))
        except socket.timeout:
            if idle_ok and not buf: raise
            if stop is not None and stop.is_set(): raise ConnectionError("stopped") from None
            continue
        if not chunk: raise ConnectionError("peer closed")
        buf += chunk
    return bytes(buf)

def read_frame(sock, stop=None):
    """Read one packet. Returns (header, payload) for a good frame,
    (header, None) for a CRC-corrupt frame (discarded per S2.6, framing
    intact), or a STREAM_END header with payload b''. Raises DesyncError
    on header-rule failure, ConnectionError on EOF."""
    hdr = parse_header(recv_exact(sock, 32, stop, idle_ok=True))
    if hdr["payload_len"] == 0:  # STREAM_END (validated in parse_header)
        # F-P1 (lane S5-VIEWER-CHAIN case 9b; the Witness fixed this
        # class as F-W1): a len-0 payload's CRC is crc32(b"") == 0.
        # A STREAM_END carrying any other CRC is forged/corrupt --
        # return it as a corrupt packet (payload None), never as a
        # genuine console end.
        if hdr["payload_crc"] != crc32(b""):
            return hdr, None
        return hdr, b""
    payload = recv_exact(sock, hdr["payload_len"], stop)
    if crc32(payload) != hdr["payload_crc"]:
        return hdr, None
    return hdr, payload

def account_counter(last_counters, dropped, hdr, corrupt=False):
    """Per-screen counter-gap accounting for the live view (F-P2;
    matches wcapture.CaptureCore._note_packet exactly).

    last_counters / dropped are dicts keyed by screen_id, mutated in
    place. A CRC-corrupt packet ARRIVED (framing intact), so its
    counter is spent: it advances last_counters with no gap counted
    (the corrupt count already names it; counting a gap too would
    invent a phantom drop). A good packet whose counter jumps ahead
    adds (counter - last - 1) mod 2**32 to dropped, unless that gap
    exceeds 2**31, which is a counter reset / fresh sender reusing
    counters, not a drop avalanche. STREAM_END spends no counter."""
    if hdr["flags"] & FLAG_STREAM_END:
        return
    sid = hdr["screen_id"]
    if corrupt:
        last_counters[sid] = hdr["counter"]
        return
    last = last_counters.get(sid)
    if last is not None:
        gap = (hdr["counter"] - last - 1) & 0xFFFFFFFF
        if gap <= 0x7FFFFFFF:
            dropped[sid] = dropped.get(sid, 0) + gap
        # else: counter reset / desync of the counter itself
    last_counters[sid] = hdr["counter"]

def decode_jpeg(payload, w, h):
    """Decode one payload with Pillow; returns RGB bytes or None."""
    if Image is None: raise RuntimeError("Pillow required for the WCF2 viewer")
    if payload[:2] != b"\xff\xd8" or payload[-2:] != b"\xff\xd9": return None
    try:
        img = Image.open(io.BytesIO(payload))
        img.load()
    except Exception:
        return None
    if img.size != (w, h): return None
    return img.convert("RGB").tobytes()

# ---------------- discovery (PROTOCOL S6) ----------------
def probe(ip, timeout=1.0):
    """Send one WCFP? probe; return (tcp_port, version) or None."""
    nonce = struct.pack("<I", 0x5A17C0DE)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(b"WCFP?" + nonce, (ip, UDP_PORT))
        data, _ = s.recvfrom(64)
    except OSError:
        return None
    finally:
        s.close()
    if len(data) != 12 or data[:5] != b"WCFP!" or data[5:9] != nonce: return None
    port, version = struct.unpack("<HB", data[9:12])
    return port, version

# ---------------- live view ----------------
def display_ppm(rgb, w, h, scale=2):
    """Binary PPM for Tk's PhotoImage, nearest-neighbour upscaled by an
    integer `scale`. Uses Pillow's C resize (the old per-pixel Python
    loop cost ~100 ms per top frame, which was the viewer's real fps
    ceiling); scale 1 passes the pixels through."""
    if scale != 1:
        if Image is None: raise RuntimeError("Pillow required for the WCF2 viewer")
        rgb = Image.frombytes("RGB", (w, h), rgb).resize(
            (w * scale, h * scale), Image.NEAREST).tobytes()
        w, h = w * scale, h * scale
    return b"P6\n%d %d\n255\n" % (w, h) + rgb

def receiver(sock, out_q, stop, sinks=()):
    """Socket thread: read + decode frames, hand ready PPM bytes (or a
    final status string) to the Tk thread through out_q. The Tk
    thread never blocks on the network, so the window stays
    responsive and closes cleanly even when the console goes quiet.
    sinks: callables sink(sid, jpeg_payload, w, h, rgb) run here for
    every good frame (recording, the OBS HTTP hub), so they see every
    frame even when the window is busy. A failing sink is reported
    once and dropped; it never stops the stream."""
    stats = {"last": {}, "dropped": {0: 0, 1: 0}, "corrupt": 0}
    sinks = list(sinks)
    try:
        while not stop.is_set():
            try:
                hdr, payload = read_frame(sock, stop)
            except socket.timeout:
                continue   # a quiet console is not an error; keep waiting
            account_counter(stats["last"], stats["dropped"], hdr,
                            corrupt=(payload is None))
            if payload is None:
                stats["corrupt"] += 1
            elif not payload:
                out_q.put(("end", "console ended the stream"))
                return
            else:
                rgb = decode_jpeg(payload, hdr["width"], hdr["height"])
                if rgb is None:
                    stats["corrupt"] += 1
                else:
                    sid = hdr["screen_id"]
                    for sink in list(sinks):
                        try:
                            sink(sid, payload, hdr["width"], hdr["height"], rgb)
                        except Exception as e:   # noqa: BLE001 -- isolate sinks
                            sinks.remove(sink)
                            out_q.put(("note", f"output stopped: {type(e).__name__}: {e}"))
                    drgb, dw, dh = upscale_to_display(
                        rgb, sid, hdr["width"], hdr["height"])
                    if out_q is not None:
                        try:
                            out_q.put_nowait(("frame", sid, drgb, dw, dh,
                                              hdr["resolution_label"], len(payload)))
                        except Exception:   # noqa: BLE001 -- full: UI is behind, skip
                            pass
            try:
                out_q.put_nowait(("stats", dict(stats["last"]), dict(stats["dropped"]),
                                  stats["corrupt"]))
            except Exception:   # noqa: BLE001 -- full: the next one will do
                pass
    except (OSError, ConnectionError, DesyncError, RuntimeError) as e:
        if not stop.is_set():
            out_q.put(("end", f"{type(e).__name__}: {e}"))

def format_status(fps, kbps, dropped, corrupt, res, idle_s):
    """One status-bar line (pure; covered by --selftest).
    fps: {sid: frames/s}; kbps: payload kilobits/s; dropped: {sid: n};
    res: {sid: label}; idle_s: seconds since the last frame (None =
    no frame yet)."""
    parts = ["top %.1f fps" % fps.get(0, 0.0), "bottom %.1f fps" % fps.get(1, 0.0),
             "%.0f kbit/s" % kbps,
             "dropped top=%d bottom=%d" % (dropped.get(0, 0), dropped.get(1, 0)),
             "corrupt %d" % corrupt]
    if res:
        parts.append("res " + ", ".join(res[k] for k in sorted(res)))
    if idle_s is None:
        parts.append("waiting for the first frame")
    elif idle_s >= 2.0:
        parts.append("no frames for %.0f s (lid shut with sleep_pause=on? Wi-Fi?)" % idle_s)
    return " | ".join(parts)

def save_screenshot(images, prefix=None):
    """Save the newest decoded frame of each screen as PNG; returns paths.
    images: {sid: (rgb_bytes, w, h)}."""
    prefix = prefix or time.strftime("3dscap-%Y%m%d-%H%M%S")
    paths = []
    for sid, (rgb, w, h) in sorted(images.items()):
        path = "%s-%s.png" % (prefix, SCREENS[sid][0])
        Image.frombytes("RGB", (w, h), rgb).save(path)
        paths.append(path)
    return paths

class Outputs:
    """Recording + HTTP hub shared by the window and headless modes."""

    def __init__(self, http_port=None, http_bind="127.0.0.1", record_fps=30,
                 record_dir="."):
        self.hub = MjpegHub(http_bind, http_port) if http_port is not None else None
        self.rec = None
        self.record_fps, self.record_dir = record_fps, record_dir
        self.lock = threading.Lock()

    def sink(self, sid, payload, w, h, rgb):
        if self.hub:
            self.hub.publish(sid, payload)
        with self.lock:
            rec = self.rec
        if rec:
            rec.add(sid, payload, w, h, rgb)

    def toggle_record(self):
        """Start or stop; returns a status message."""
        with self.lock:
            rec, self.rec = self.rec, None
            if rec is None:
                prefix = os.path.join(self.record_dir,
                                      time.strftime("3dscap-%Y%m%d-%H%M%S"))
                self.rec = Recorder(prefix, fps=self.record_fps)
                return "recording to %s-*.avi (r to stop)" % prefix
        paths = rec.close()
        return ("saved " + ", ".join(paths)) if paths else "recording stopped (no frames)"

    def recording(self):
        return self.rec is not None

    def close(self):
        msg = self.toggle_record() if self.recording() else None
        if self.hub:
            self.hub.close()
        return msg


def connect(ip, port=None, use_probe=True, timeout=10.0):
    if port is None:
        port = TCP_PORT
        if use_probe:
            found = probe(ip)
            if found: port = found[0]
    sock = socket.create_connection((ip, port), timeout=timeout)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.settimeout(1.0)   # short, so the receiver can notice stop
    return sock, port


def headless(ip, outputs, port=None, use_probe=True, timeout=10.0, duration=None):
    """No window: stream into the outputs (HTTP hub and/or recording)
    until Ctrl+C, the console ends the stream, or duration seconds."""
    import queue
    sock, port = connect(ip, port, use_probe, timeout)
    out_q = queue.Queue()
    stop = threading.Event()
    t = threading.Thread(target=receiver, args=(sock, out_q, stop, [outputs.sink]), daemon=True)
    t.start()
    t0 = time.time(); frames = 0; reason = "stopped"
    try:
        while True:
            try:
                item = out_q.get(timeout=0.5)
            except queue.Empty:
                item = None
            if item and item[0] == "frame": frames += 1
            elif item and item[0] == "end": reason = item[1]; break
            elif item and item[0] == "note": print(item[1])
            if duration is not None and time.time() - t0 >= duration: break
    except KeyboardInterrupt:
        pass
    stop.set()
    try: sock.close()
    except OSError: pass
    t.join(2.0)
    msg = outputs.close()
    print(f"headless: {frames} frames in {time.time() - t0:.1f} s ({reason})")
    if msg: print(msg)
    return 0


def view(ip, port=None, scale=2, use_probe=True, timeout=10.0, layout="stacked",
         outputs=None, obs=False, borderless=False, geometry=None, record=False,
         test_keys=None):
    """The window. Keys: see viewer_extras.HELP_LINES (h in the window).
    Returns the settings to remember (layout, geometry)."""
    import queue
    import tkinter as tk
    outputs = outputs or Outputs()
    sock, port = connect(ip, port, use_probe, timeout)
    root = tk.Tk(); root.title("3DS Capture viewer")
    root.configure(bg="black")
    if borderless:
        root.overrideredirect(True)
    if obs or borderless:
        root.resizable(False, False)
    if geometry:
        try:
            # position only in OBS/borderless mode: the size is fixed
            root.geometry(geometry if not (obs or borderless) else
                          "+" + geometry.split("+", 1)[1] if "+" in geometry else geometry)
        except tk.TclError:
            pass
    screens = tk.Frame(root, bg="black"); screens.pack()
    labels = {}
    state = {"layout": layout, "clean": obs, "help": False}
    for sid in (0, 1):
        name, w, h = SCREENS[sid]
        img = tk.PhotoImage(width=w * scale, height=h * scale)
        lbl = tk.Label(screens, image=img, text=name, compound="top", bg="black",
                       fg="gray70", bd=0, highlightthickness=0)
        lbl.image = img
        labels[sid] = lbl
    def place_screens():
        for sid in (0, 1):
            labels[sid].pack_forget()
        for sid in (0, 1):
            labels[sid].pack(side="left" if state["layout"] == "side" else "top", anchor="n")
            labels[sid].configure(compound="none" if state["clean"] else "top")
    place_screens()
    status = tk.Label(root, text="connecting... (h = help)", anchor="w", font=("TkFixedFont", 9))
    keys = tk.Label(root, text="h = help   s = screenshot   r = record   q / Esc = quit",
                    anchor="w", font=("TkFixedFont", 8), fg="gray40")
    helpbox = tk.Label(root, text=help_text(), justify="left", anchor="w",
                       font=("TkFixedFont", 9), bg="#202020", fg="white", padx=8, pady=6)
    def place_bars():
        for wdg in (status, keys, helpbox): wdg.pack_forget()
        if state["help"]: helpbox.pack(fill="x")
        if not state["clean"]:
            status.pack(fill="x"); keys.pack(fill="x")
    place_bars()
    latest = {}
    out_q = queue.Queue(maxsize=8)
    stop = threading.Event()
    threading.Thread(target=receiver, args=(sock, out_q, stop, [outputs.sink]),
                     daemon=True).start()
    if record:
        status.configure(text=outputs.toggle_record())
    st = {"n": {0: 0, 1: 0}, "t": time.time(), "last": {}, "dropped": {0: 0, 1: 0},
          "corrupt": 0, "res": {}, "bytes": 0, "last_frame": None, "note": None}
    result = {"layout": layout, "geometry": None}
    def on_close():
        result["layout"] = state["layout"]
        try: result["geometry"] = root.geometry()
        except tk.TclError: pass
        stop.set()
        try: sock.close()
        except OSError: pass
        msg = outputs.close()
        if msg: print(msg)
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", on_close)
    def note(text):
        st["note"] = (text, time.time())
        status.configure(text=text)
        if state["clean"]: root.title("3DS Capture viewer -- " + text)
    def on_key(ev):
        k = ev.keysym
        if k in ("q", "Escape"):
            on_close()
        elif k == "s" and latest:
            try:
                note("saved " + ", ".join(save_screenshot(latest)))
            except OSError as e:
                note(f"screenshot failed: {e}")
        elif k == "r":
            try:
                note(outputs.toggle_record())
            except OSError as e:
                note(f"recording failed: {e}")
        elif k == "h":
            state["help"] = not state["help"]; place_bars()
        elif k == "l":
            state["layout"] = "side" if state["layout"] == "stacked" else "stacked"
            place_screens()
        elif k == "o":
            state["clean"] = not state["clean"]; place_screens(); place_bars()
    root.bind("<Key>", on_key)
    def pump():
        newest = {}
        try:
            while True:   # drain: show only the newest frame per screen
                item = out_q.get_nowait()
                if item[0] == "frame": newest[item[1]] = item
                elif item[0] == "stats": st["last"], st["dropped"], st["corrupt"] = item[1:]
                elif item[0] == "note": note(item[1])
                elif item[0] == "end":
                    root.title(f"3DS Capture viewer -- disconnected ({item[1]})")
                    status.configure(text=f"disconnected: {item[1]}   (q to close)")
                    return
        except queue.Empty:
            pass
        for sid, (_k, _s, drgb, dw, dh, label, nbytes) in newest.items():
            new = tk.PhotoImage(data=display_ppm(drgb, dw, dh, 1 if scale == 1 else scale))
            labels[sid].configure(image=new, text=label)
            labels[sid].image = new
            latest[sid] = (drgb, dw, dh)
            st["n"][sid] += 1; st["res"][sid] = label
            st["bytes"] += nbytes; st["last_frame"] = time.time()
        now = time.time()
        if now - st["t"] >= 1.0:
            dt = now - st["t"]
            res = "; ".join(st["res"][s] for s in sorted(st["res"])) or "no frames yet"
            rec = " [REC]" if outputs.recording() else ""
            root.title(f"3DS Capture viewer {ip}{rec} -- top {st['n'][0]/dt:.1f} fps "
                       f"bottom {st['n'][1]/dt:.1f} fps res: {res}")
            idle = None if st["last_frame"] is None else now - st["last_frame"]
            if st["note"] is None or now - st["note"][1] > 4.0:
                status.configure(text=format_status(
                    {k: v / dt for k, v in st["n"].items()}, st["bytes"] * 8 / 1000.0 / dt,
                    st["dropped"], st["corrupt"], st["res"], idle) + rec)
            st["n"] = {0: 0, 1: 0}; st["t"] = now; st["bytes"] = 0
        root.after(15, pump)
    if test_keys:   # tools/viewer_gui_smoke.py: press keys once frames flow
        pending = list(test_keys)
        def press():
            if not latest:
                root.after(100, press); return
            k = pending.pop(0)
            on_key(type("Ev", (), {"keysym": k})())
            if pending: root.after(300, press)
        root.after(300, press)
    root.after(15, pump); root.mainloop()
    stop.set()
    return result

# ---------------- selftest ----------------
def synthetic_rgb(screen_id, seq, dims=None):
    """Upright RGB test image with large solid blocks (JPEG-friendly spot
    pixels at block centres) mirroring the console patterns' palette."""
    if dims is None:
        name, w, h = SCREENS[screen_id]
    else:
        w, h = dims
    img = Image.new("RGB", (w, h), (0, 0, 0))
    px = img.load()
    if screen_id == 0:
        bars = [(255,255,255),(255,255,0),(0,255,255),(0,255,0),(255,0,255),(255,0,0),(0,0,255),(0,0,0)]
        bw = w // 8
        for i, c in enumerate(bars):
            for x in range(i * bw, (i + 1) * bw):
                for y in range(min(160, (h * 2) // 3)): px[x, y] = c
    else:
        stripes = [(128,0,255),(255,0,128),(0,128,255),(0,255,128),(128,255,0),(255,64,0)]
        sh = h // 6
        for i, c in enumerate(stripes):
            for y in range(i * sh, (i + 1) * sh):
                for x in range(w): px[x, y] = c
        for x in range(w):
            for y in list(range(4)) + list(range(h - 4, h)): px[x, y] = (255, 255, 0)
        for y in range(h):
            for x in list(range(4)) + list(range(w - 4, w)): px[x, y] = (255, 255, 0)
    return img

def encode_jpeg(img):
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=QUALITY, subsampling=2)  # 4:2:0 per PROTOCOL S4
    return buf.getvalue()

def selftest_extras(outdir):
    """Review pass 3: settings, AVI recording, OBS HTTP hub, sinks,
    headless end-to-end. Returns a short summary string."""
    import json
    import shutil
    import subprocess
    import tempfile
    import urllib.error
    import urllib.request
    import viewer_extras as vx
    tmp = tempfile.mkdtemp(prefix="3dscap-viewer-")
    try:
        # settings: round trip, unknown keys dropped, corrupt -> {}
        sp = os.path.join(tmp, "cfg", "viewer.json")
        assert vx.load_settings(sp) == {}
        assert vx.save_settings({"ip": "192.168.1.50", "layout": "side", "bogus": 1}, sp) == sp
        vx.save_settings({"scale": 3, "port": None}, sp)
        assert vx.load_settings(sp) == {"ip": "192.168.1.50", "layout": "side", "scale": 3}
        with open(sp, "w") as f: f.write("{not json")
        assert vx.load_settings(sp) == {}
        os.environ["THREEDSCAP_VIEWER_SETTINGS"] = sp
        assert vx.settings_path() == sp
        del os.environ["THREEDSCAP_VIEWER_SETTINGS"]

        # AVI: constant-rate timing, gap fill, half-res upscale, readback
        top = [encode_jpeg(synthetic_rgb(0, i)) for i in range(3)]
        bot_img = synthetic_rgb(1, 0, dims=(160, 120))
        bot_half = encode_jpeg(bot_img)
        bot_half_rgb = bot_img.convert("RGB").tobytes()
        rec = vx.Recorder(os.path.join(tmp, "rec"), fps=30)
        rec.add(0, top[0], 400, 240, now=10.0)
        rec.add(0, top[1], 400, 240, now=10.1)     # due: 4 frames (2 repeats)
        rec.add(0, top[2], 400, 240, now=10.11)    # same slot: not written
        rec.add(1, bot_half, 160, 120, bot_half_rgb, now=10.0)
        paths = rec.close()
        assert [os.path.basename(x) for x in paths] == ["rec-top.avi", "rec-bottom.avi"], paths
        w, h, fps, frames = vx.read_avi(paths[0])
        assert (w, h, fps, len(frames)) == (400, 240, 30, 4), (w, h, fps, len(frames))
        assert frames[0] == top[0] and frames[1] == top[0] and frames[3] == top[1], "gap fill order"
        w, h, fps, frames = vx.read_avi(paths[1])
        with Image.open(io.BytesIO(frames[0])) as im:
            assert (w, h) == (320, 240) and im.size == (320, 240), "half-res upscaled"
        ff = shutil.which("ffprobe")
        ffprobe = "skipped"
        if ff:
            out = subprocess.run([ff, "-v", "error", "-count_frames", "-show_entries",
                                  "stream=codec_name,width,height,nb_read_frames",
                                  "-of", "json", paths[0]], capture_output=True, text=True,
                                 timeout=30)
            st = json.loads(out.stdout)["streams"][0]
            assert st["codec_name"] == "mjpeg" and st["width"] == 400 and \
                int(st["nb_read_frames"]) == 4, st
            ffprobe = "ok"
        # rollover before the AVI size limit
        old_limit = vx.AVI_LIMIT
        vx.AVI_LIMIT = 4096 + 3 * len(top[0])
        try:
            wr = vx.AviMjpegWriter(os.path.join(tmp, "roll.avi"), 400, 240, 30)
            for i in range(8): wr.add(top[i % 3], now=float(i) / 30)
            parts = wr.close()
        finally:
            vx.AVI_LIMIT = old_limit
        assert len(parts) >= 2 and sum(len(vx.read_avi(x)[3]) for x in parts) == 8, parts

        # OBS HTTP hub
        hub = vx.MjpegHub("127.0.0.1", 0)
        base = "http://127.0.0.1:%d" % hub.port
        def get(path, n=None):
            with urllib.request.urlopen(base + path, timeout=5) as r:
                return r.status, r.headers.get("Content-Type"), (r.read(n) if n else r.read())
        try:
            try:
                get("/bottom.jpg"); raise AssertionError("503 expected")
            except urllib.error.HTTPError as e:
                assert e.code == 503
            hub.publish(0, top[1])
            assert get("/top.jpg")[2] == top[1]
            assert b"/top.mjpg" in get("/obs/top")[2] and b"Browser Source" in get("/")[2]
            code, ctype, chunk = get("/top.mjpg", n=len(top[1]))
            assert ctype.startswith("multipart/x-mixed-replace") and b"--3dscapframe" in chunk \
                and top[1][:64] in chunk, ctype
            try:
                get("/nope"); raise AssertionError("404 expected")
            except urllib.error.HTTPError as e:
                assert e.code == 404
        finally:
            hub.close()

        # receiver sinks: every frame reaches them; a failing sink is
        # dropped with a note and the stream carries on
        import queue
        a, b2 = socket.socketpair()
        a.settimeout(1.0)
        seen = []
        def bad_sink(*_a): raise ValueError("boom")
        q = queue.Queue()
        for i in range(3):
            pl = top[i]; b2.sendall(build_header(0, i, pl, 1000 + i) + pl)
        b2.sendall(build_header(0, 3, b"", 2000, FLAG_STREAM_END))
        receiver(a, q, threading.Event(), [bad_sink, lambda *x: seen.append(x[0])])
        items = []
        while not q.empty(): items.append(q.get())
        assert len(seen) == 3, seen
        assert sum(1 for i in items if i[0] == "note") == 1
        assert items[-1][0] == "end" or any(i[0] == "end" for i in items)
        a.close(); b2.close()

        # headless end-to-end: local fake console -> recording + hub
        srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
        sport = srv.getsockname()[1]
        def serve():
            c, _ = srv.accept()
            for i in range(6):
                for sid in (0, 1):
                    pl = encode_jpeg(synthetic_rgb(sid, i))
                    c.sendall(build_header(sid, i, pl, 1000 + i * 33) + pl)
                time.sleep(0.04)
            c.sendall(build_header(0, 6, b"", 2000, FLAG_STREAM_END)); c.close(); srv.close()
        threading.Thread(target=serve, daemon=True).start()
        outs = Outputs(http_port=0, record_dir=tmp)
        msg = outs.toggle_record()
        assert msg.startswith("recording to"), msg
        headless("127.0.0.1", outs, port=sport, use_probe=False, timeout=5, duration=10)
        avis = sorted(x for x in os.listdir(tmp) if x.startswith("3dscap-") and x.endswith(".avi"))
        assert len(avis) == 2, avis
        nfr = [len(vx.read_avi(os.path.join(tmp, x))[3]) for x in avis]
        assert all(n >= 1 for n in nfr), nfr
        assert all(k in help_text() for k in ("h ", "s ", "r ", "l ", "o ", "q / Esc"))
        return (f"settings=ok avi=ok ffprobe={ffprobe} avi_rollover={len(parts)}parts "
                f"http=ok sinks=ok headless_avi_frames={nfr} help=ok")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def selftest(pairs=10, corrupt_top_counter=5):
    assert Image is not None, "Pillow required"
    # PROTOCOL S2.7/S2.8 packing vectors first.
    assert crc32(b"123456789") == 0xCBF43926
    vec = HDR.pack(b"WCF2", 2, 32, 0, 0, 1, 0, 8, 80, 0, 400, 240, 9, 1000, crc32(b"123456789"))
    assert vec.hex() == "574346320220000001000000000850009001f00009000000e80300002639f4cb", vec.hex()

    srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0)); srv.listen(1); port = srv.getsockname()[1]
    def serve():
        conn, _ = srv.accept()
        tick = 1000
        for seq in range(pairs):
            for sid in (0, 1):
                payload = encode_jpeg(synthetic_rgb(sid, seq))
                flags = FLAG_CONFIG_CHANGED if seq == 0 else 0
                wire = payload
                if sid == 0 and seq == corrupt_top_counter:
                    wire = bytearray(payload); wire[len(wire) // 2] ^= 0xFF; wire = bytes(wire)
                    # header keeps the ORIGINAL payload's CRC -> CRC mismatch on receipt
                conn.sendall(build_header(sid, seq, payload, tick, flags) + wire)
                tick += 50
        conn.close(); srv.close()
    threading.Thread(target=serve, daemon=True).start()

    cli = socket.create_connection(("127.0.0.1", port), timeout=5)
    good = {0: [], 1: []}; corrupt = 0; decoded = {}
    total_packets = pairs * 2
    for _ in range(total_packets):
        hdr, payload = read_frame(cli)   # the real receive path
        if payload is None:
            corrupt += 1
            assert hdr["screen_id"] == 0 and hdr["counter"] == corrupt_top_counter, hdr
            continue
        rgb = decode_jpeg(payload, hdr["width"], hdr["height"])
        assert rgb is not None, f"decode failed screen={hdr['screen_id']} counter={hdr['counter']}"
        good[hdr["screen_id"]].append(hdr["counter"])
        decoded[hdr["screen_id"]] = rgb
    cli.close()

    assert corrupt == 1, corrupt
    exp_top = [s for s in range(pairs) if s != corrupt_top_counter]
    assert good[0] == exp_top, good[0]          # advancing, one gap at the corrupt counter
    assert good[1] == list(range(pairs)), good[1]  # advancing by exactly 1
    gap_top = (good[0][-1] - good[0][0] + 1) - len(good[0])
    assert gap_top == 1

    def px(rgb, w, x, y):
        i = (y * w + x) * 3; return tuple(rgb[i:i+3])
    def close(c, exp, tol=14): return all(abs(a - b) <= tol for a, b in zip(c, exp, strict=True))
    top, bot = decoded[0], decoded[1]
    checks = [("top(60,10)=yellow", close(px(top, 400, 60, 10), (255, 255, 0))),
              ("top(10,10)=white", close(px(top, 400, 10, 10), (255, 255, 255))),
              ("bottom(160,60)=pink", close(px(bot, 320, 160, 60), (255, 0, 128))),
              ("bottom(160,10)=purple", close(px(bot, 320, 160, 10), (128, 0, 255))),
              ("bottom(160,238)=yellow-border", close(px(bot, 320, 160, 238), (255, 255, 0)))]
    for name, ok in checks: assert ok, (name,)

    # ---- half-res phase (amendment S4/S7): legal half triples parse,
    # decode at half size, upscale to native display size, and carry
    # an honest label; every other triple / flag mismatch desyncs.
    srv2 = socket.socket(); srv2.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv2.bind(("127.0.0.1", 0)); srv2.listen(1); port2 = srv2.getsockname()[1]
    def serve2():
        conn, _ = srv2.accept()
        for seq in range(3):
            for sid in (0, 1):
                dims = HALF_SCREENS[sid][1:]
                payload = encode_jpeg(synthetic_rgb(sid, seq, dims=dims))
                conn.sendall(build_header(sid, seq, payload, 2000,
                                          FLAG_CONFIG_CHANGED if seq == 0 else 0,
                                          dims=dims) + payload)
        conn.close(); srv2.close()
    threading.Thread(target=serve2, daemon=True).start()
    cli2 = socket.create_connection(("127.0.0.1", port2), timeout=5)
    half_labels = {}
    for _ in range(6):
        hdr, payload = read_frame(cli2)
        assert hdr["half_res"] and hdr["slice_count"] == 4, hdr
        rgb = decode_jpeg(payload, hdr["width"], hdr["height"])
        assert rgb is not None and len(rgb) == hdr["width"] * hdr["height"] * 3
        drgb, dw, dh = upscale_to_display(rgb, hdr["screen_id"], hdr["width"], hdr["height"])
        name, nw, nh = SCREENS[hdr["screen_id"]]
        assert (dw, dh) == (nw, nh) and len(drgb) == nw * nh * 3
        assert "half-res" in hdr["resolution_label"] and "upscaled" in hdr["resolution_label"], hdr
        half_labels[hdr["screen_id"]] = hdr["resolution_label"]
    cli2.close()
    assert "native" in resolution_label(0, 400, 240)
    def raw_hdr(sid, w, h, flags, sc=8):
        return HDR.pack(b"WCF2", 2, 32, sid, flags, 0, 0, sc, QUALITY, 0, w, h, 4, 0, 0)
    bad = [(0, 200, 120, 0, 4), (0, 400, 240, FLAG_RES_HALF, 8),
           (1, 200, 120, FLAG_RES_HALF, 4), (0, 160, 120, FLAG_RES_HALF, 4),
           (0, 100, 60, FLAG_RES_HALF, 2), (1, 320, 120, 0, 8),
           (0, 200, 120, FLAG_RES_HALF, 8)]  # last: wrong slice_count
    for sid, w, h, fl, sc in bad:
        try:
            parse_header(raw_hdr(sid, w, h, fl, sc))
        except DesyncError:
            continue
        raise AssertionError(f"malformed header accepted: {(sid, w, h, fl, sc)}")

    # ---- F-P1 regression (S5-VIEWER-CHAIN case 9b): a forged
    # STREAM_END (CRC 0xDEADBEEF) must come back as a corrupt packet
    # (payload None), never as a genuine end; the genuine END after
    # it (CRC == crc32(b"") == 0) is still accepted, framing intact.
    fp_a, fp_b = socket.socketpair()
    fp_payload = b"abc"
    fp_wire = build_header(0, 0, fp_payload, 3000, 0) + fp_payload
    fp_forged = bytearray(build_header(0, 1, b"", 3000, FLAG_STREAM_END))
    struct.pack_into("<I", fp_forged, 28, 0xDEADBEEF)
    fp_genuine = build_header(0, 2, b"", 3000, FLAG_STREAM_END)
    def fp_send():
        fp_a.sendall(fp_wire + bytes(fp_forged) + fp_genuine); fp_a.close()
    threading.Thread(target=fp_send, daemon=True).start()
    fp_b.settimeout(5)
    _h, fp_p1 = read_frame(fp_b); assert fp_p1 == fp_payload, fp_p1
    _h, fp_p2 = read_frame(fp_b)
    assert fp_p2 is None and (_h["flags"] & FLAG_STREAM_END), (_h, fp_p2)
    _h, fp_p3 = read_frame(fp_b); assert fp_p3 == b"", fp_p3
    fp_b.close()
    fp1_checks = 3  # good frame ok, forged END rejected, genuine END ok

    # ---- F-P2 regression (S5-VIEWER-CHAIN case 4b): the live
    # view()'s own accounting (account_counter, called by view() at
    # intake) reports the exact drop count for a known gap.
    ac_last, ac_dropped = {}, {0: 0, 1: 0}
    def ac_feed(sid, counter, corrupt=False):
        account_counter(ac_last, ac_dropped,
                        {"screen_id": sid, "counter": counter, "flags": 0},
                        corrupt=corrupt)
    for c in (0, 1, 2, 6, 7): ac_feed(0, c)   # counters 3,4,5 never arrive
    for c in (0, 1): ac_feed(1, c)
    assert ac_dropped == {0: 3, 1: 0}, ac_dropped   # exact gap: 3 dropped
    ac_feed(0, 8, corrupt=True)   # corrupt packet spends its counter...
    ac_feed(0, 9)                 # ...so no phantom gap for it
    assert ac_dropped == {0: 3, 1: 0}, ac_dropped
    # Counter reset / fresh sender (gap > 2**31) is not an avalanche,
    # and a clean 2**32 wraparound counts no drops either.
    rs_last, rs_dropped = {}, {0: 0, 1: 0}
    for c in (10, 0):
        account_counter(rs_last, rs_dropped,
                        {"screen_id": 0, "counter": c, "flags": 0})
    assert rs_dropped[0] == 0, rs_dropped
    wr_last, wr_dropped = {}, {0: 0, 1: 0}
    for c in (0xFFFFFFFE, 0xFFFFFFFF, 0, 1):
        account_counter(wr_last, wr_dropped,
                        {"screen_id": 0, "counter": c, "flags": 0})
    assert wr_dropped[0] == 0, wr_dropped
    fp2_checks = 4  # exact gap, corrupt-spends-counter, reset rule, wrap rule

    import os
    outdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "build-out")
    os.makedirs(outdir, exist_ok=True)
    for sid, rgb in decoded.items():
        name, w, h = SCREENS[sid]
        with open(os.path.join(outdir, f"selftest-{name}.ppm"), "wb") as fh:
            fh.write(b"P6\n%d %d\n255\n" % (w, h) + rgb)
    # viewer polish (review pass 2): status line + screenshot helper
    line = format_status({0: 29.96, 1: 10.0}, 1234.4, {0: 1, 1: 0}, 2,
                         {0: "top 400x240", 1: "bottom 160x120 (half)"}, 0.1)
    assert line.startswith("top 30.0 fps | bottom 10.0 fps | 1234 kbit/s | dropped top=1 bottom=0 | corrupt 2"), line
    assert "res top 400x240, bottom 160x120 (half)" in line and "no frames" not in line, line
    assert "no frames for 5 s" in format_status({}, 0, {}, 0, {}, 5.0)
    assert "waiting for the first frame" in format_status({}, 0, {}, 0, {}, None)
    shots = save_screenshot({sid: (rgb, SCREENS[sid][1], SCREENS[sid][2])
                             for sid, rgb in decoded.items()},
                            prefix=os.path.join(outdir, "selftest-shot"))
    for path in shots:
        with Image.open(path) as im:
            assert im.size == (SCREENS[0][1], SCREENS[0][2]) or im.size == (SCREENS[1][1], SCREENS[1][2])
    extras = selftest_extras(outdir)
    print(f"PASS selftest wcf2 packets={total_packets} header_parse=ok packing_vector=ok crc_vector=ok "
          f"crc_corrupt_dropped={corrupt} (top counter {corrupt_top_counter}, no crash, framing intact) "
          f"counters_top={good[0]} counters_bottom={good[1]} gap_top={gap_top} "
          f"spot_pixels=" + ",".join(n for n, _ in checks) +
          f" half_res=6_frames_ok labels={half_labels} malformed_rejected={len(bad)}"
          f" f_p1_checks={fp1_checks} forged_end_rejected=1 genuine_end_ok=1"
          f" f_p2_checks={fp2_checks} gap_dropped={ac_dropped}"
          f" status_line=ok screenshots={len(shots)} extras=[{extras}]"
          f" artifacts={outdir}/selftest-top.ppm,{outdir}/selftest-bottom.ppm")
    return 0

def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(
        description="WCF2 viewer for the 3DS Capture streaming module.",
        epilog="Needs Pillow (pip install -r requirements.txt) and Tk (bundled with "
               "python.org Python). In the window press h for the key list. The last "
               "console IP, layout and window position are remembered in "
               + settings_path() + " (--forget clears it).")
    ap.add_argument("ip", nargs="?", help="console IP address (default: the last one used)")
    ap.add_argument("--selftest", action="store_true", help="run the built-in PC-side self-test and exit")
    ap.add_argument("--probe", action="store_true", help="send one unicast discovery probe to IP and exit")
    ap.add_argument("--port", type=int, help="TCP data port (default: from discovery, else 39733)")
    ap.add_argument("--no-probe", action="store_true", help="skip the discovery probe and connect straight to --port/39733")
    ap.add_argument("--scale", type=int, choices=(1, 2, 3), help="window zoom factor (default: last used, else 2)")
    ap.add_argument("--timeout", type=float, default=10.0, help="TCP connect timeout in seconds (default 10)")
    ap.add_argument("--layout", choices=("stacked", "side"),
                    help="stacked (like the console) or side-by-side (default: last used, else stacked)")
    ap.add_argument("--record", action="store_true",
                    help="start recording at once (r in the window toggles); one MJPEG .avi per screen")
    ap.add_argument("--record-fps", type=int, default=30, help="recording frame rate (default 30)")
    ap.add_argument("--record-dir", default=".", help="folder for recordings (default: current folder)")
    ap.add_argument("--http", type=int, metavar="PORT", nargs="?", const=8090,
                    help="serve the screens for OBS at http://127.0.0.1:PORT/ (default port 8090)")
    ap.add_argument("--http-bind", default="127.0.0.1",
                    help="address the HTTP server listens on (default 127.0.0.1 = this PC only)")
    ap.add_argument("--obs", action="store_true",
                    help="OBS mode: fixed-size window, black background, no status lines (o toggles)")
    ap.add_argument("--borderless", action="store_true",
                    help="no title bar or border (use with --obs; q / Esc still quits)")
    ap.add_argument("--no-window", action="store_true",
                    help="headless: no window, only --http and/or --record (Ctrl+C stops)")
    ap.add_argument("--duration", type=float, help="headless: stop after N seconds")
    ap.add_argument("--forget", action="store_true", help="delete the remembered settings and exit")
    ap.add_argument("--test-keys", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.selftest: return selftest()
    if a.forget:
        try: os.remove(settings_path()); print("forgot " + settings_path())
        except FileNotFoundError: print("nothing saved")
        return 0
    saved = load_settings()
    ip = a.ip or saved.get("ip")
    if not ip and not a.probe and not a.no_window:
        ip = _ask_ip()          # double-clicked with no IP yet: ask in a small window
    if not ip: ap.error("console IP address required the first time (or --selftest)")
    if not a.ip: print(f"using the last console IP {ip} (from {settings_path()})")
    if a.probe:
        r = probe(ip)
        print(r if r else f"not found: no WCFP! reply from {ip}:{UDP_PORT}")
        return 0 if r else 1
    if Image is None:
        print("Pillow is required: pip install -r requirements.txt", file=sys.stderr); return 2
    scale = a.scale or saved.get("scale") or 2
    if scale not in (1, 2, 3): scale = 2
    layout = a.layout or saved.get("layout") or "stacked"
    if layout not in ("stacked", "side"): layout = "stacked"
    if a.no_window and a.http is None and not a.record:
        ap.error("--no-window needs --http and/or --record")
    try:
        outputs = Outputs(a.http, a.http_bind, a.record_fps, a.record_dir)
    except OSError as e:
        print(f"could not start the HTTP server on {a.http_bind}:{a.http}: {e}", file=sys.stderr)
        return 1
    if outputs.hub:
        print(f"OBS / browser: http://127.0.0.1:{outputs.hub.port}/  "
              f"(Browser Source: http://127.0.0.1:{outputs.hub.port}/obs/top)")
    try:
        if a.no_window:
            if a.record: print(outputs.toggle_record())
            save_settings({"ip": ip, "port": a.port})
            return headless(ip, outputs, port=a.port, use_probe=not a.no_probe,
                            timeout=a.timeout, duration=a.duration)
        res = view(ip, port=a.port, scale=scale, use_probe=not a.no_probe, timeout=a.timeout,
                   layout=layout, outputs=outputs, obs=a.obs, borderless=a.borderless,
                   geometry=saved.get("geometry"), record=a.record,
                   test_keys=a.test_keys.split(",") if a.test_keys else None)
    except OSError as e:
        outputs.close()
        print(f"could not connect to {ip}: {e}", file=sys.stderr)
        _gui_error(f"Could not connect to the 3DS at {ip}.\n\n{e}\n\n"
                   "Is the module started in the launcher, and are the 3DS and PC on the same Wi-Fi?\n"
                   "Next time it will ask for the IP again.")
        save_settings({"ip": ""})
        return 1
    save_settings({"ip": ip, "port": a.port, "scale": scale, "layout": res["layout"],
                   "geometry": res["geometry"]})
    return 0

def _ask_ip():
    """Small Tk prompt for the console IP (used when started by double-click)."""
    try:
        import tkinter as tk
        from tkinter import simpledialog
        root = tk.Tk(); root.withdraw()
        ip = simpledialog.askstring("3DS Capture",
            "Enter your 3DS's IP address\n(the launcher shows it when you start the module):",
            parent=root)
        root.destroy()
        return (ip or "").strip() or None
    except Exception:
        return None

def _gui_error(msg):
    """Show an error box when there is no console to print to (pythonw / shortcut)."""
    if sys.stderr is not None and getattr(sys.stderr, "isatty", lambda: False)():
        return
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk(); root.withdraw()
        messagebox.showerror("3DS Capture", msg, parent=root); root.destroy()
    except Exception:
        pass

if __name__ == "__main__":
    sys.exit(main())
