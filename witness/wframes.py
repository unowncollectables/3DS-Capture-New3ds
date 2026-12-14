"""THE WITNESS -- v2 screenshot frames: PNG encoding + persistence.

The live core keeps only the newest frame per tag in memory. For
the filmstrip, the pinned park-moment frame and the Ghost Packet,
frames have to live on disk. This module is that layer:

  * png_bytes_from_rgb565 / png_bytes_from_rgb -- a minimal
    stdlib PNG encoder (zlib, filter-0 scanlines). Tkinter reads
    PNG natively on every platform Nate uses, and a PNG is what
    "save this frame" should hand him -- never a PPM.
  * FrameStore -- writes frames under <captures>/frames/<stem>/,
    where <stem> is the capture filename without ".log", so a
    session's pictures sit in one findable place and travel with
    its Ghost Packet. Park-moment frames are PINNED: pinning
    writes pinned-park[-N].png and that file is never overwritten
    by anything -- later frames, later parks, later runs. The
    frame on screen when the engine died is evidence; it does not
    get rotated away.

No Tkinter here: the selftest exercises all of it headless.
"""

import os
import struct
import zlib

import wcore

FRAMES_DIRNAME = "frames"


def _png_chunk(typ, data):
    return (struct.pack(">I", len(data)) + typ + data
            + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF))


def png_bytes_from_rgb(rgb, w, h):
    """Encode packed RGB bytes (w*h*3) as a PNG (8-bit, colour
    type 2, filter 0 per scanline). Raises ValueError on a size
    mismatch -- callers must not guess at broken frames."""
    if w <= 0 or h <= 0 or len(rgb) != w * h * 3:
        raise ValueError("rgb buffer does not match %dx%d" % (w, h))
    raw = bytearray()
    stride = w * 3
    for y in range(h):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 6))
            + _png_chunk(b"IEND", b""))


def png_bytes_from_rgb565(data, w, h):
    """PNG for a console frame: little-endian RGB565, expanded to
    RGB via the same decode the live display uses."""
    if len(data) != w * h * 2:
        raise ValueError("frame buffer does not match %dx%d" % (w, h))
    ppm = wcore.rgb565_to_ppm(data, w, h)
    header_end = ppm.index(b"\n255\n") + len(b"\n255\n")
    return png_bytes_from_rgb(ppm[header_end:], w, h)


def frame_png(frame):
    """PNG bytes for a wcore.Frame, or None if the frame's buffer
    doesn't match its declared geometry (a lying header must not
    take the UI down with it)."""
    try:
        return png_bytes_from_rgb565(frame.data, frame.w, frame.h)
    except (ValueError, IndexError):
        return None


def capture_stem(capture_path):
    """'witness-SAM-31-20261206-190501.log' -> the same, minus .log.
    Accepts a full path or a bare filename."""
    name = os.path.basename(capture_path or "")
    return name[:-4] if name.endswith(".log") else name


class FrameStore(object):
    """Per-session frame files under <captures>/frames/<stem>/."""

    def __init__(self, captures_dir):
        self.root = os.path.join(captures_dir, FRAMES_DIRNAME)

    def session_dir(self, stem):
        return os.path.join(self.root, stem)

    def _ensure(self, stem):
        path = self.session_dir(stem)
        os.makedirs(path, exist_ok=True)
        return path

    def save_frame(self, stem, frame, when=None):
        """Persist a received frame as PNG; returns the path, or
        None if the frame was malformed. `when` is a datetime for
        the filename (default: the frame's receive time)."""
        png = frame_png(frame)
        if png is None:
            return None
        when = when or frame.rx_wall
        stamp = when.strftime("%H%M%S") if when else "000000"
        folder = self._ensure(stem)
        name = "frame-%s-%s.png" % (frame.frame_id, stamp)
        path = os.path.join(folder, name)
        n = 2
        while os.path.exists(path):
            name = "frame-%s-%s-%d.png" % (frame.frame_id, stamp, n)
            path = os.path.join(folder, name)
            n += 1
        with open(path, "wb") as fh:
            fh.write(png)
        return path

    def pin_frame(self, stem, frame):
        """Persist THE park-moment frame. The first pin in a
        session is pinned-park.png; a later park in the same
        session gets pinned-park-2.png, -3, ... -- a pin is never
        overwritten, by anything, ever."""
        png = frame_png(frame)
        if png is None:
            return None
        folder = self._ensure(stem)
        path = os.path.join(folder, "pinned-park.png")
        n = 2
        while os.path.exists(path):
            path = os.path.join(folder, "pinned-park-%d.png" % n)
            n += 1
        with open(path, "wb") as fh:
            fh.write(png)
        return path

    def frames_for(self, stem):
        """All saved frame paths for a session, oldest first
        (pins sort by name among the rest; the UI re-sorts for
        display). Empty list for a session with no frames."""
        folder = self.session_dir(stem)
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            return []
        return [os.path.join(folder, n) for n in names
                if n.endswith(".png")]

    def pinned_for(self, stem):
        """The pinned park frames for a session, in pin order."""
        return [p for p in self.frames_for(stem)
                if os.path.basename(p).startswith("pinned-park")]
