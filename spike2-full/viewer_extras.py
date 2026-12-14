"""viewer_extras.py -- recording, OBS/HTTP output and saved settings for
pc_viewer.py (review pass 3). Pure Python + Pillow, no other deps.

  AviMjpegWriter   record frames to an MJPEG .avi (plays in VLC, mpv,
                   Windows "Movies & TV", imports into editors/OBS).
                   Constant frame rate: wall-clock gaps are filled by
                   repeating the previous frame, so playback speed is
                   real time. Full-res frames are stored exactly as the
                   console sent them (no re-encode); half-res frames are
                   upscaled to the native size and re-encoded, since a
                   video track has one size. Rolls to a new file before
                   the AVI 1.0 2 GB limit.
  MjpegHub         a tiny local HTTP server for OBS:
                     /top.mjpg  /bottom.mjpg   live MJPEG streams
                     /top.jpg   /bottom.jpg    the newest still
                     /obs/top   /obs/bottom    a bare page for an OBS
                                               Browser Source
                     /                         index with links
                   Binds 127.0.0.1 unless told otherwise.
  load_settings / save_settings   last console IP, port, scale, layout,
                   window geometry, in a small JSON file.
"""
import io
import json
import os
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from PIL import Image
except ImportError:
    Image = None

NATIVE = {0: ("top", 400, 240), 1: ("bottom", 320, 240)}

# ---------------- settings ----------------

def settings_path():
    """%APPDATA%/3dscapture/viewer.json on Windows, else
    $XDG_CONFIG_HOME (or ~/.config)/3dscapture/viewer.json. The env var
    THREEDSCAP_VIEWER_SETTINGS overrides (tests use it)."""
    p = os.environ.get("THREEDSCAP_VIEWER_SETTINGS")
    if p:
        return p
    base = os.environ.get("APPDATA") if os.name == "nt" else None
    if not base:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
            os.path.expanduser("~"), ".config")
    return os.path.join(base, "3dscapture", "viewer.json")


SETTING_KEYS = ("ip", "port", "scale", "layout", "geometry", "http_port")


def load_settings(path=None):
    """Return the saved settings dict ({} if none or unreadable)."""
    try:
        with open(path or settings_path(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(d, dict):
        return {}
    return {k: d[k] for k in SETTING_KEYS if k in d}


def save_settings(updates, path=None):
    """Merge the updates dict into the saved settings (atomic replace).
    Returns the path, or None if it could not be written (never raises:
    a read-only profile must not break the viewer)."""
    path = path or settings_path()
    d = load_settings(path)
    d.update({k: v for k, v in updates.items() if k in SETTING_KEYS and v is not None})
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1, sort_keys=True)
        os.replace(tmp, path)
        return path
    except OSError:
        return None

# ---------------- AVI (MJPEG) ----------------

AVI_LIMIT = 1_900_000_000      # roll before the 2 GB AVI 1.0 limit
AVIF_HASINDEX = 0x10


def _chunk(fourcc, data):
    pad = b"\0" if len(data) & 1 else b""
    return fourcc + struct.pack("<I", len(data)) + data + pad


class AviMjpegWriter:
    """One video track of MJPEG frames at a constant frame rate."""

    def __init__(self, path, width, height, fps=30):
        self.base_path, self.w, self.h, self.fps = path, width, height, int(fps)
        self.part = 0
        self.paths = []
        self.frames_written = 0      # all parts
        self.frames_given = 0
        self._t0 = None
        self._last = None
        self._open(path)

    # -- file layout --
    def _hdrl(self, nframes, max_bytes):
        us = int(round(1_000_000 / self.fps))
        avih = struct.pack("<IIIIIIIIIIIIII", us, max_bytes * self.fps, 0,
                           AVIF_HASINDEX, nframes, 0, 1, max_bytes,
                           self.w, self.h, 0, 0, 0, 0)
        strh = struct.pack("<4s4sIHHIIIIIIIIhhhh", b"vids", b"MJPG", 0, 0, 0, 0,
                           1, self.fps, 0, nframes, max_bytes, 0xFFFFFFFF, 0,
                           0, 0, self.w, self.h)
        strf = struct.pack("<IiiHH4sIiiII", 40, self.w, self.h, 1, 24, b"MJPG",
                           self.w * self.h * 3, 0, 0, 0, 0)
        strl = b"LIST" + struct.pack("<I", 4 + 8 + len(strh) + 8 + len(strf)) + \
            b"strl" + _chunk(b"strh", strh) + _chunk(b"strf", strf)
        body = b"hdrl" + _chunk(b"avih", avih) + strl
        return b"LIST" + struct.pack("<I", len(body)) + body

    def _open(self, path):
        self.path = path
        self.paths.append(path)
        self.f = open(path, "wb")
        self.index = []              # (offset from 'movi', size)
        self.max_bytes = 0
        hdrl = self._hdrl(0, 0)
        self.f.write(b"RIFF\0\0\0\0AVI " + hdrl)
        self.movi_pos = self.f.tell()          # LIST size field follows
        self.f.write(b"LIST\0\0\0\0movi")

    def _finish_part(self):
        f = self.f
        movi_end = f.tell()
        idx = b"".join(b"00dc" + struct.pack("<III", 0x10, off, size)
                       for off, size in self.index)
        f.write(_chunk(b"idx1", idx))
        end = f.tell()
        f.seek(4); f.write(struct.pack("<I", end - 8))
        f.seek(12); f.write(self._hdrl(len(self.index), self.max_bytes))
        f.seek(self.movi_pos + 4); f.write(struct.pack("<I", movi_end - self.movi_pos - 8))
        f.close()

    def _write_chunk(self, jpeg):
        if self.f.tell() + len(jpeg) + 16 * (len(self.index) + 2) > AVI_LIMIT:
            self._finish_part()
            self.part += 1
            root, ext = os.path.splitext(self.base_path)
            self._open("%s-part%d%s" % (root, self.part + 1, ext or ".avi"))
        off = self.f.tell() - (self.movi_pos + 8)
        self.f.write(_chunk(b"00dc", jpeg))
        self.index.append((off, len(jpeg)))
        self.max_bytes = max(self.max_bytes, len(jpeg))
        self.frames_written += 1

    def add(self, jpeg, now=None):
        """Add one frame received at wall time now (seconds)."""
        now = time.monotonic() if now is None else now
        self.frames_given += 1
        if self._t0 is None:
            self._t0 = now
            self._write_chunk(jpeg)
            self._last = jpeg
            return
        target = int((now - self._t0) * self.fps) + 1   # frames due so far
        while self.frames_written < target - 1:          # fill the gap
            self._write_chunk(self._last)
        if self.frames_written < target:
            self._write_chunk(jpeg)
        self._last = jpeg       # faster than fps: newest replaces, no write

    def close(self):
        if self.f and not self.f.closed:
            self._finish_part()
        return self.paths


def to_native_jpeg(sid, payload, w, h, rgb=None, quality=85):
    """Full-res: the console's JPEG as-is. Half-res: upscale to the
    native size and re-encode (one size per video track)."""
    _name, nw, nh = NATIVE[sid]
    if (w, h) == (nw, nh):
        return payload
    if Image is None:
        raise RuntimeError("Pillow required")
    img = (Image.frombytes("RGB", (w, h), rgb) if rgb is not None
           else Image.open(io.BytesIO(payload)).convert("RGB"))
    out = io.BytesIO()
    img.resize((nw, nh), Image.BILINEAR).save(out, "JPEG", quality=quality)
    return out.getvalue()


class Recorder:
    """Per-screen AVI files under one name prefix; thread-safe."""

    def __init__(self, prefix, fps=30, screens=(0, 1)):
        self.prefix, self.fps, self.screens = prefix, fps, set(screens)
        self.writers = {}
        self.lock = threading.Lock()
        self.closed = False

    def add(self, sid, payload, w, h, rgb=None, now=None):
        if sid not in self.screens:
            return
        jpeg = to_native_jpeg(sid, payload, w, h, rgb)
        with self.lock:
            if self.closed:
                return
            wr = self.writers.get(sid)
            if wr is None:
                name, nw, nh = NATIVE[sid]
                wr = self.writers[sid] = AviMjpegWriter(
                    "%s-%s.avi" % (self.prefix, name), nw, nh, self.fps)
            wr.add(jpeg, now)

    def close(self):
        with self.lock:
            self.closed = True
            paths = []
            for sid in sorted(self.writers):
                paths += self.writers[sid].close()
            return paths


def read_avi(path):
    """Minimal reader for tests: (width, height, fps, [jpeg bytes])."""
    with open(path, "rb") as f:
        d = f.read()
    assert d[:4] == b"RIFF" and d[8:12] == b"AVI ", "not an AVI"
    assert struct.unpack_from("<I", d, 4)[0] == len(d) - 8, "RIFF size"
    i = d.index(b"avih")
    us, = struct.unpack_from("<I", d, i + 8)
    nframes, = struct.unpack_from("<I", d, i + 8 + 16)
    w, h = struct.unpack_from("<II", d, i + 8 + 32)
    m = d.index(b"movi")
    msize, = struct.unpack_from("<I", d, m - 4)
    p, end, frames = m + 4, m - 4 + 4 + msize, []
    while p < end:
        cc, size = d[p:p + 4], struct.unpack_from("<I", d, p + 4)[0]
        if cc == b"00dc":
            frames.append(d[p + 8:p + 8 + size])
        p += 8 + size + (size & 1)
    assert d[end:end + 4] == b"idx1", "idx1 after movi"
    assert len(frames) == nframes, (len(frames), nframes)
    return w, h, round(1_000_000 / us), frames

# ---------------- HTTP / MJPEG for OBS ----------------

BOUNDARY = b"3dscapframe"

INDEX_HTML = """<!doctype html><title>3DS Capture</title>
<body style="font-family:sans-serif;background:#111;color:#ddd">
<h3>3DS Capture -- local stream</h3>
<p>OBS: add a <b>Browser Source</b> with URL <code>http://HOST/obs/top</code>
(width 400, height 240) and/or <code>http://HOST/obs/bottom</code> (320 x 240).
Scale the source up in OBS as you like.</p>
<p><a href="/top.mjpg">/top.mjpg</a> | <a href="/bottom.mjpg">/bottom.mjpg</a> |
<a href="/top.jpg">/top.jpg</a> | <a href="/bottom.jpg">/bottom.jpg</a></p>
<img src="/top.mjpg" width="400" height="240"><br>
<img src="/bottom.mjpg" width="320" height="240">
</body>"""

OBS_HTML = """<!doctype html><html><head><style>
html,body{margin:0;background:#000;overflow:hidden;height:100%%}
img{width:100%%;height:100%%;object-fit:contain;image-rendering:pixelated}
</style></head><body><img src="/%s.mjpg"></body></html>"""


class MjpegHub:
    """Holds the newest JPEG per screen and serves it over HTTP."""

    def __init__(self, bind="127.0.0.1", port=8090):
        self.cond = threading.Condition()
        self.latest = {}             # sid -> (seq, jpeg)
        self.seq = 0
        self.stopping = False
        hub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def _send(self, code, ctype, body):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = self.path.split("?", 1)[0]
                names = {"top": 0, "bottom": 1}
                if path in ("/", "/index.html"):
                    host = self.headers.get("Host", "127.0.0.1")
                    self._send(200, "text/html; charset=utf-8",
                               INDEX_HTML.replace("HOST", host).encode())
                elif path.startswith("/obs/") and path[5:] in names:
                    self._send(200, "text/html; charset=utf-8",
                               (OBS_HTML % path[5:]).encode())
                elif path.endswith(".jpg") and path[1:-4] in names:
                    item = hub.latest.get(names[path[1:-4]])
                    if item is None:
                        self._send(503, "text/plain", b"no frame yet\n")
                    else:
                        self._send(200, "image/jpeg", item[1])
                elif path.endswith(".mjpg") and path[1:-5] in names:
                    self._stream(names[path[1:-5]])
                else:
                    self._send(404, "text/plain", b"not found\n")

            def _stream(self, sid):
                self.send_response(200)
                self.send_header("Content-Type",
                                 "multipart/x-mixed-replace; boundary=" + BOUNDARY.decode())
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                last = -1
                try:
                    while True:
                        with hub.cond:
                            hub.cond.wait_for(
                                lambda last=last: hub.stopping or
                                hub.latest.get(sid, (-1,))[0] != last, timeout=5.0)
                            if hub.stopping:
                                return
                            item = hub.latest.get(sid)
                        if item is None or item[0] == last:
                            continue
                        last, jpeg = item
                        self.wfile.write(b"--" + BOUNDARY + b"\r\nContent-Type: image/jpeg\r\n"
                                         b"Content-Length: %d\r\n\r\n" % len(jpeg) + jpeg + b"\r\n")
                        self.wfile.flush()
                except (OSError, ConnectionError):
                    return

        self.server = ThreadingHTTPServer((bind, port), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.bind = bind
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.2}, daemon=True)
        self.thread.start()

    def publish(self, sid, jpeg):
        with self.cond:
            self.seq += 1
            self.latest[sid] = (self.seq, jpeg)
            self.cond.notify_all()

    def close(self):
        with self.cond:
            self.stopping = True
            self.cond.notify_all()
        self.server.shutdown()
        self.server.server_close()

# ---------------- help text ----------------

HELP_LINES = (
    ("h", "show / hide this help"),
    ("s", "save a PNG screenshot of each screen"),
    ("r", "start / stop recording (MJPEG .avi per screen)"),
    ("l", "switch layout: stacked <-> side by side"),
    ("o", "OBS clean mode: hide the status lines (window capture)"),
    ("q / Esc", "quit (saves IP, layout and window position)"),
)


def help_text():
    return "\n".join("%-8s %s" % kv for kv in HELP_LINES)
