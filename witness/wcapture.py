"""THE WITNESS -- WCF2 capture viewer core (DESIGN Phase 3).

WHY this module exists: beside the UDP log stream The Witness has
always received, the 3DS capture sysmodule streams real pictures --
one baseline JPEG per frame per screen -- over a single TCP
connection (protocol WCF2, pinned in
~/workspace/3ds-capture/lanes/design-protocol/PROTOCOL.md). This
module is the headless receiver for that stream: TCP framing,
validation, discovery, drop counting, and a pure-Python JPEG
decoder. No tkinter is imported here (the house rule that makes
the selftest possible); wui builds the CAPTURE tab on top of it.

THE JPEG PROBLEM, and the honest answer to it: the app is
stdlib-only and Tk's PhotoImage cannot load JPEG, and Python's
stdlib has no JPEG decoder at all. So this module carries a small
baseline-DCT JPEG decoder written in pure Python (decode_jpeg).
It is SLOW by native standards -- measured on this machine against
real 400x240 q70 frames from the encoder host-test lane (see
TAB.md for the numbers): hundreds of milliseconds per frame, i.e.
a display rate of a few frames per second, not the stream's 30.
The design accepts that plainly instead of pretending otherwise:

  * the socket thread NEVER decodes. It frames, CRC-checks and
    files each frame into a one-deep-per-screen slot;
  * a separate decode worker takes a frame only when it is idle
    (drop-if-busy): if a newer frame for the same screen is
    already waiting when the worker finishes, the stale one is
    shed and counted (display_dropped), never queued up. The
    picture Nate sees is always recent, just not every frame;
  * nothing in the receive path can be back-pressured by the
    decoder, so a slow decoder costs display rate, never stream
    health, and the drop counters say exactly what it cost.

Decoder scope, stated plainly: baseline DCT (SOF0/SOF1), Huffman
entropy coding, 1-4 components, any sampling factors (4:2:0 and
4:4:4 both handled; chroma upsampling is nearest-neighbour),
restart markers, 8-bit samples. Progressive JPEG and arithmetic
coding are NOT supported and raise JpegError -- WCF2 pins baseline
4:2:0 with standard Huffman tables (PROTOCOL section 4), so a
conforming console stream never needs more.

WCF2 receiver rules implemented here (PROTOCOL sections 2.5/2.6):
32-byte header, little-endian; validation in the pinned order;
a CRC mismatch discards ONE frame and the stream continues; any
header-rule failure means the stream is desynchronised -- the
connection is closed and discovery re-enters, never a byte-scan
resync. Rule 4 is the AMENDED rule (half-res amendment SS4):
exactly four legal (screen, width, height) triples -- the native
pair plus (0, 200x120) and (1, 160x120) -- with the RES_HALF flag
set iff the frame is half-res and slice_count 4 (half) / 8 (full);
half-res frames decode at their true size and are labelled with
their true resolution (resolution_label / snapshot "resolution"),
never presented as native. Per-screen frame counters give the drop count by wrapping
gap arithmetic; a gap over 2^31 is a counter reset, not a drop
avalanche. TCP is a stream: reads are buffered and packets are
split on header_len + payload_len only -- there is no datagram
boundary, and feed_bytes() (the headless entry the selftest
drives) shares its parser with the socket loop.

Discovery is vendored from the discovery-viewer lane as
wdiscovery.py and follows DESIGN 4.2 / PROTOCOL 6.4: last-known
IP first (probe-verified), then the unicast /24 sweep (UDP probe,
then TCP-connect fallback), then manual entry -- the typed-IP
floor that is always available. Broadcast is never used. The
last-known IP is only handed back to the UI for persistence
after the first CRC-valid frame arrives (PROTOCOL 6.4.4): a
device that merely answers a probe can never poison it.

There is NO viewer-to-console control path in WCF2 (PROTOCOL
1.3: the data channel is strictly one-way; a connecting socket
is the subscription). So this module sends nothing but discovery
probes: the adaptive ladder is the console governor's business,
and the tab's job is to DISPLAY the rung the stream headers
report (quality / CONFIG_CHANGED), not to steer it.

Threads: exactly two daemon threads -- the manager thread
(discovery + connect + socket receive loop) and the decode
worker. All shared state sits under one threading.RLock (the
wcore pattern). Events reach the UI only through a bounded
queue; frame events are droppable, state events evict the oldest
queued event rather than block (wcore._emit semantics).

Event vocabulary (this module's own queue, drained by wui._poll;
wcore's queue and the UDP log path are untouched):
    ("cap_state", state_word, detail)   connect/discovery changes
    ("cap_frame", screen_id, counter, tick_ms, w, h, rgb_bytes)
                                        counter/tick_ms are the
                                        frame's own WCF2 header
                                        values (latency hooks H2,
                                        lane S2-M2 PATCH-PROPOSAL:
                                        consumers correlate and
                                        age frames by counter, no
                                        payload hashing needed)
    ("cap_persist", ip)                 first CRC-valid frame seen:
                                        the UI may save last-known
"""

import logging
import os
import queue
import socket
import struct
import threading
import time
import zlib
from operator import mul

_log = logging.getLogger("wcapture")

try:
    import wdiscovery
except ImportError:            # discovery is how the tab finds a
    wdiscovery = None          # console; without it, manual entry
                               # (typed IP) still works on its own

# -- WCF2 pins (PROTOCOL.md) -----------------------------------------
DATA_PORT = 39733              # TCP data port (console default)
DISCOVERY_PORT = 39734         # UDP discovery port (fixed)
HEADER_LEN = 32
MAGIC = b"WCF2"
LEGACY_MAGIC = b"WCF1"
VERSION = 2
MAX_PAYLOAD = 163840           # PROTOCOL 3.3 staging ceiling
FLAG_DROP_BEFORE = 0x01
FLAG_CONFIG_CHANGED = 0x02
FLAG_STREAM_END = 0x04
FLAG_RES_HALF = 0x08           # half-res amendment SS4: bit 3
SCREENS = {0: (400, 240), 1: (320, 240)}   # screen_id -> (w, h)
SCREEN_NAMES = {0: "Top screen", 1: "Bottom screen"}
# Half-res amendment (PROTOCOL-AMENDMENT-HALFRES.md SS4, as landed
# in module-stream wire.c / governor ladder_variant switch): the
# only other legal (screen, w, h) triples. Scale is derived from
# the header dimensions; RES_HALF must be set iff the frame is
# half-res, and slice_count is 4 for a half-res frame, 8 full-res.
HALF_SCREENS = {0: (200, 120), 1: (160, 120)}


def is_half_res(screen_id, width, height):
    """True when (width, height) is screen_id's half-res size."""
    return HALF_SCREENS.get(screen_id) == (width, height)


def resolution_label(screen_id, width, height):
    """Honest UI label (amendment SS7.2, mirroring the standalone
    viewer's): a half-res frame is NEVER presented as native; it
    is named with its true size and the native display size it is
    upscaled to. Full-res frames are named native."""
    name = SCREEN_NAMES.get(screen_id, "Screen %d" % screen_id)
    nw, nh = SCREENS.get(screen_id, (width, height))
    if is_half_res(screen_id, width, height):
        return "%s %dx%d half-res (upscaled to %dx%d)" % (
            name, width, height, nw, nh)
    return "%s %dx%d native" % (name, width, height)

# The adaptive ladder, PROTOCOL 5.2, in order. The viewer only
# displays it; the console governor owns stepping (PROTOCOL 1.3).
# (rung name, top fps, jpeg quality, bottom fps)
LADDER = (
    ("R0", 30, 80, 10),
    ("R1", 30, 70, 5),
    ("R2", 20, 70, 5),
    ("R3", 20, 55, 2),
    ("R4", 15, 55, 0),
    ("R5", 10, 40, 0),
)
START_RUNG = "R2"              # PROTOCOL 5.5: every session starts here

EVENTS_MAX = 8                 # decoded RGB frames are ~288 KB each;
                               # a deep queue would be a memory bug,
                               # not a buffer
CONNECT_TIMEOUT_S = 1.5        # PROTOCOL 6.4.4
FIRST_FRAME_WAIT_S = 2.0       # PROTOCOL 6.4.4
RECV_CHUNK = 65536

_HEADER = struct.Struct("<4sBBBBI BBBB HH III")
# offsets per PROTOCOL 2.3 (the struct above is parsed field-wise
# in parse_header; keep the two in step)
assert _HEADER.size == HEADER_LEN


def rung_for_quality(quality):
    """The highest ladder rung whose quality matches `quality`
    (the header carries quality, not the rung; R1/R2 share q70
    and R3/R4 share q55, so this names the best case and the UI
    words it that way). None for an off-ladder quality."""
    for name, _fps, q, _bfps in LADDER:
        if q == quality:
            return name
    return None


def ladder_monotonic():
    """True when the ladder sheds in PROTOCOL 5.2's order: fps,
    quality and bottom fps never rise as the rung number grows."""
    return all(
        LADDER[i][1] >= LADDER[i + 1][1]
        and LADDER[i][2] >= LADDER[i + 1][2]
        and LADDER[i][3] >= LADDER[i + 1][3]
        for i in range(len(LADDER) - 1))


# =====================================================================
# Pure-Python baseline JPEG decoder
# =====================================================================

class JpegError(Exception):
    """The payload is not a JPEG this decoder can read. Counted
    and dropped by the receiver; never fatal to the stream."""


_ZIGZAG = (
    0, 1, 8, 16, 9, 2, 3, 10,
    17, 24, 32, 25, 18, 11, 4, 5,
    12, 19, 26, 33, 40, 48, 41, 34,
    27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36,
    29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46,
    53, 60, 61, 54, 47, 55, 62, 63,
)

# 1-D IDCT coefficient columns: _IDCT_COL[x][u] is the weight of
# frequency u in output sample x, with the 1/2 * C(u) scaling of
# the JPEG IDCT folded in. Dot products run through
# sum(map(mul, ...)) so the multiply-accumulate loop itself is
# C-speed; only the bookkeeping is Python.
import math as _math
_IDCT_COL = tuple(
    tuple(0.5 * (0.7071067811865476 if u == 0 else 1.0)
          * _math.cos((2 * x + 1) * u * _math.pi / 16.0)
          for u in range(8))
    for x in range(8))

# YCbCr -> RGB contribution tables (BT.601, JPEG studio range)
_CR_R = tuple(int(round(1.402 * (i - 128))) for i in range(256))
_CB_B = tuple(int(round(1.772 * (i - 128))) for i in range(256))
_CB_G = tuple(int(round(-0.344136 * (i - 128))) for i in range(256))
_CR_G = tuple(int(round(-0.714136 * (i - 128))) for i in range(256))
_CLIP = tuple(0 if i < 0 else 255 if i > 255 else i
              for i in range(-256, 512))
_CLIP_OFF = 256


class _Huff(object):
    __slots__ = ("lookup",)

    def __init__(self, counts, symbols):
        # lookup[(code_length, code)] = symbol; decode walks one
        # bit at a time (max 16) -- simple, and the tables a
        # baseline stream carries are small.
        self.lookup = {}
        code = 0
        pos = 0
        for length in range(1, 17):
            for _ in range(counts[length - 1]):
                self.lookup[(length, code)] = symbols[pos]
                pos += 1
                code += 1
            code <<= 1


def _decode_jpeg_impl(data):
    """Decode one baseline JPEG. Returns (width, height, rgb)
    with rgb a bytes object of width*height*3, upright, top row
    first -- exactly what WCF2 puts on the wire (PROTOCOL 4).
    Raises JpegError on anything unsupported or malformed."""
    if len(data) < 4 or data[0] != 0xFF or data[1] != 0xD8:
        raise JpegError("not a JPEG (no SOI)")
    qtables = {}
    htables = {}
    components = None
    width = height = 0
    restart_interval = 0
    pos = 2
    scan_start = None
    n = len(data)
    while pos + 1 < n:
        if data[pos] != 0xFF:
            raise JpegError("marker expected at %d" % pos)
        marker = data[pos + 1]
        pos += 2
        if marker == 0xD9:                       # EOI
            break
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue                             # standalone markers
        if pos + 2 > n:
            raise JpegError("truncated segment")
        seglen = (data[pos] << 8) | data[pos + 1]
        if seglen < 2 or pos + seglen > n + 2:
            # allow a final segment that runs to the buffer end
            if pos + seglen > n + 2:
                raise JpegError("segment overruns buffer")
        seg = data[pos + 2: pos + seglen]
        if marker == 0xDB:                       # DQT
            p = 0
            while p < len(seg):
                pq = seg[p] >> 4
                tq = seg[p] & 0x0F
                p += 1
                if pq == 0:
                    vals = list(seg[p:p + 64])
                    p += 64
                else:
                    vals = [(seg[p + 2 * i] << 8) | seg[p + 2 * i + 1]
                            for i in range(64)]
                    p += 128
                if len(vals) != 64:
                    raise JpegError("short quant table")
                # DQT stores values in zigzag scan order; keep
                # them that way -- the entropy decoder indexes
                # the table by scan position, not raster position
                qtables[tq] = vals
        elif marker == 0xC0 or marker == 0xC1:   # SOF0 / SOF1
            if seg[0] != 8:
                raise JpegError("only 8-bit samples supported")
            height = (seg[1] << 8) | seg[2]
            width = (seg[3] << 8) | seg[4]
            ncomp = seg[5]
            components = []
            p = 6
            for _ in range(ncomp):
                cid, hv, tq = seg[p], seg[p + 1], seg[p + 2]
                components.append({
                    "id": cid, "h": hv >> 4, "v": hv & 0x0F,
                    "tq": tq, "dc": None, "ac": None,
                    "pred": 0, "plane": None,
                })
                p += 3
            if not (width and height and components):
                raise JpegError("empty SOF")
        elif marker == 0xC2:
            raise JpegError("progressive JPEG not supported")
        elif marker == 0xC4:                     # DHT
            p = 0
            while p < len(seg):
                tc_th = seg[p]
                p += 1
                counts = list(seg[p:p + 16])
                p += 16
                total = sum(counts)
                symbols = list(seg[p:p + total])
                p += total
                if len(symbols) != total:
                    raise JpegError("short huffman table")
                htables[(tc_th >> 4, tc_th & 0x0F)] = _Huff(counts,
                                                            symbols)
        elif marker == 0xDD:                     # DRI
            restart_interval = (seg[0] << 8) | seg[1]
        elif marker == 0xDA:                     # SOS
            ncomp = seg[0]
            p = 1
            by_id = {c["id"]: c for c in components or []}
            for _ in range(ncomp):
                cid, tt = seg[p], seg[p + 1]
                p += 2
                comp = by_id.get(cid)
                if comp is None:
                    raise JpegError("SOS names unknown component")
                comp["dc"] = htables.get((0, tt >> 4))
                comp["ac"] = htables.get((1, tt & 0x0F))
                if comp["dc"] is None or comp["ac"] is None:
                    raise JpegError("missing huffman table")
            scan_start = pos + seglen
            break
        pos += seglen
    if components is None or scan_start is None:
        raise JpegError("no SOS / SOF found")
    if width * height > MAX_DECODE_PIXELS:
        # F-2: refuse before the per-MCU block lists and planes
        # below are sized by these attacker-controlled numbers
        raise JpegError("JPEG claims %dx%d -- over the decode "
                        "size cap" % (width, height))

    # -- entropy decode -------------------------------------------
    maxh = max(c["h"] for c in components)
    maxv = max(c["v"] for c in components)
    mcux = (width + 8 * maxh - 1) // (8 * maxh)
    mcuy = (height + 8 * maxv - 1) // (8 * maxv)
    for c in components:
        bw = mcux * c["h"]
        bh = mcuy * c["v"]
        c["bw"] = bw
        c["bh"] = bh
        c["blocks"] = [None] * (bw * bh)
        c["qt"] = qtables.get(c["tq"])
        if c["qt"] is None:
            raise JpegError("missing quant table")

    raw = data
    rp = scan_start          # raw byte position in the scan data
    bitbuf = 0               # one byte at a time: restart markers
    bitcnt = 0               # stay byte-aligned this way

    def _fill():
        nonlocal rp, bitbuf, bitcnt
        if rp >= len(raw):
            bitbuf = 0xFF
            bitcnt = 8
            return
        b = raw[rp]
        if b == 0xFF:
            nxt = raw[rp + 1] if rp + 1 < len(raw) else 0xD9
            if nxt == 0x00:
                rp += 2
                bitbuf = 0xFF
                bitcnt = 8
                return
            # a marker (EOI / restart not handled by caller):
            # pad with 1-bits, do not consume it
            bitbuf = 0xFF
            bitcnt = 8
            return
        rp += 1
        bitbuf = b
        bitcnt = 8

    def _decode(table):
        nonlocal bitcnt
        code = 0
        lookup = table.lookup
        for length in range(1, 17):
            if bitcnt == 0:
                _fill()
            bitcnt -= 1
            code = (code << 1) | ((bitbuf >> bitcnt) & 1)
            sym = lookup.get((length, code))
            if sym is not None:
                return sym
        raise JpegError("bad huffman code")

    def _bits(count):
        nonlocal bitcnt
        val = 0
        for _ in range(count):
            if bitcnt == 0:
                _fill()
            bitcnt -= 1
            val = (val << 1) | ((bitbuf >> bitcnt) & 1)
        return val

    def _receive_extend(count):
        if count == 0:
            return 0
        val = _bits(count)
        if val < (1 << (count - 1)):
            val -= (1 << count) - 1
        return val

    mcu_index = 0
    for my in range(mcuy):
        for mx in range(mcux):
            if restart_interval and mcu_index \
                    and mcu_index % restart_interval == 0:
                # discard the rest of the current byte, then the
                # FF Dn marker itself (2 bytes, unstuffed)
                bitcnt = 0
                if rp + 1 < len(raw) and raw[rp] == 0xFF \
                        and 0xD0 <= raw[rp + 1] <= 0xD7:
                    rp += 2
                for c in components:
                    c["pred"] = 0
            mcu_index += 1
            for c in components:
                qt = c["qt"]
                blocks = c["blocks"]
                bw = c["bw"]
                for by in range(c["v"]):
                    for bx in range(c["h"]):
                        coef = [0] * 64
                        size = _decode(c["dc"])
                        diff = _receive_extend(size)
                        c["pred"] += diff
                        coef[0] = c["pred"] * qt[0]
                        # AC coefficients
                        k = 1
                        ac_lookup = c["ac"]
                        while k < 64:
                            rs = _decode(ac_lookup)
                            r = rs >> 4
                            s = rs & 0x0F
                            if s == 0:
                                if r == 15:      # ZRL
                                    k += 16
                                    continue
                                break            # EOB
                            k += r
                            if k > 63:
                                raise JpegError("AC run overruns block")
                            val = _receive_extend(s)
                            # scan position k: the quant table is
                            # in zigzag order (qt[k]); the block is
                            # stored in raster order (_ZIGZAG[k])
                            coef[_ZIGZAG[k]] = val * qt[k]
                            k += 1
                        blocks[(my * c["v"] + by) * bw
                               + (mx * c["h"] + bx)] = coef
    # -- IDCT + planes ---------------------------------------------
    for c in components:
        bw = c["bw"]
        bh = c["bh"]
        plane = bytearray(bw * 8 * bh * 8)
        blocks = c["blocks"]
        clip = _CLIP
        off = _CLIP_OFF
        for bi, coef in enumerate(blocks):
            bx = (bi % bw) * 8
            by = (bi // bw) * 8
            if coef is None:
                coef = [0] * 64
            if not any(coef[1:]):
                # DC-only block: every sample is DC/8 + 128
                val = clip[int(coef[0] / 8.0 + 0.5) + 128 + off]
                row = bytes((val,)) * 8
                base = by * bw * 8 + bx
                stride = bw * 8
                for yy in range(8):
                    plane[base + yy * stride:
                          base + yy * stride + 8] = row
                continue
            # rows
            tmp = [0.0] * 64
            for r in range(8):
                inp = coef[r * 8:(r + 1) * 8]
                base = r * 8
                for x in range(8):
                    tmp[base + x] = sum(map(mul, inp, _IDCT_COL[x]))
            # columns
            cols = list(zip(*[tmp[r * 8:(r + 1) * 8]
                              for r in range(8)]))
            out = [0] * 64
            for x in range(8):
                col = cols[x]
                for y in range(8):
                    out[y * 8 + x] = clip[int(
                        sum(map(mul, col, _IDCT_COL[y])) + 128.5)
                        + off]
            base = by * bw * 8 + bx
            stride = bw * 8
            for yy in range(8):
                plane[base + yy * stride:
                      base + yy * stride + 8] = bytes(
                          out[yy * 8:(yy + 1) * 8])
        c["plane"] = plane
        c["pw"] = bw * 8
        c["ph"] = bh * 8

    # -- upsample + colour convert ----------------------------------
    if len(components) == 1:
        plane = components[0]["plane"]
        pw = components[0]["pw"]
        rgb = bytearray(width * height * 3)
        for y in range(height):
            src = y * pw
            dst = y * width * 3
            for x in range(width):
                v = plane[src + x]
                rgb[dst] = v
                rgb[dst + 1] = v
                rgb[dst + 2] = v
                dst += 3
        return width, height, bytes(rgb)

    ycomp, cbcomp, crcomp = components[0], components[1], components[2]
    yp, cbp, crp = ycomp["plane"], cbcomp["plane"], crcomp["plane"]
    ypw = ycomp["pw"]
    # component pixel step in its own plane per output pixel
    cb_sx = maxh // cbcomp["h"]
    cb_sy = maxv // cbcomp["v"]
    cr_sx = maxh // crcomp["h"]
    cr_sy = maxv // crcomp["v"]
    cbpw = cbcomp["pw"]
    crpw = crcomp["pw"]
    clip = _CLIP
    off = _CLIP_OFF
    cr_r = _CR_R
    cb_b = _CB_B
    cb_g = _CB_G
    cr_g = _CR_G
    rgb = bytearray(width * height * 3)
    dst = 0
    for y in range(height):
        ysrc = y * ypw
        cbsrc = (y // cb_sy) * cbpw
        crsrc = (y // cr_sy) * crpw
        for x in range(width):
            yv = yp[ysrc + x]
            cbv = cbp[cbsrc + (x // cb_sx)]
            crv = crp[crsrc + (x // cr_sx)]
            rgb[dst] = clip[yv + cr_r[crv] + off]
            rgb[dst + 1] = clip[yv + cb_g[cbv] + cr_g[crv] + off]
            rgb[dst + 2] = clip[yv + cb_b[cbv] + off]
            dst += 3
    return width, height, bytes(rgb)


# F-2 guard (lane C1): the decoder never allocates for a picture
# bigger than this, whatever its SOF header claims. The real
# screens are 400x240 / 320x240 (96,000 pixels); the cap leaves
# generous headroom for test fixtures while a crafted
# 65535x65535 claim (4.3 billion pixels, ~0.8 GB of planes from a
# 633-byte payload in C1's repro) is refused before any block
# list or plane is allocated.
MAX_DECODE_PIXELS = 1048576


def decode_jpeg(data):
    """Decode one baseline JPEG -- the public contract wrapper.

    The implementation is _decode_jpeg_impl; this wrapper holds
    the documented contract (fuzz lane C1, finding F-1): malformed
    or truncated input raises JpegError and NOTHING else -- the
    impl's segment walkers can stray into IndexError /
    AttributeError / ZeroDivisionError on crafted bytes, and
    those are converted here, at the decoder's boundary. It also
    enforces the F-2 pixel cap once the SOF dimensions are known
    (the impl checks them again before allocating; either way a
    dimension bomb is a JpegError, never a memory event)."""
    try:
        dims = jpeg_sof_dimensions(data)
        if dims is not None and dims[0] * dims[1] > MAX_DECODE_PIXELS:
            raise JpegError(
                "JPEG claims %dx%d -- over the decode size cap"
                % dims)
        return _decode_jpeg_impl(data)
    except JpegError:
        raise
    except Exception as exc:
        raise JpegError("malformed JPEG (%s: %s)"
                        % (type(exc).__name__, exc)) from exc


def jpeg_sof_dimensions(data):
    """(width, height) from the JPEG's SOF0/1/2 segment, or None
    if no SOF is found before the scan data / end of buffer.
    Header-only walk: nothing is decoded or allocated, so this
    is safe on hostile bytes (it is the F-2 pre-decode check)."""
    if len(data) < 4 or data[0] != 0xFF or data[1] != 0xD8:
        return None
    pos = 2
    n = len(data)
    while pos + 1 < n:
        if data[pos] != 0xFF:
            return None
        marker = data[pos + 1]
        pos += 2
        if marker == 0x01 or 0xD0 <= marker <= 0xD9:
            if marker == 0xD9:
                return None
            continue
        if pos + 2 > n:
            return None
        seglen = (data[pos] << 8) | data[pos + 1]
        if seglen < 2 or pos + seglen > n + 2:
            return None
        if marker in (0xC0, 0xC1, 0xC2):
            if seglen < 7:
                return None
            height = (data[pos + 3] << 8) | data[pos + 4]
            width = (data[pos + 5] << 8) | data[pos + 6]
            return (width, height)
        if marker == 0xDA:                       # SOS: scan begins
            return None
        pos += seglen
    return None


def frame_dimensions_ok(data, width, height):
    """F-2 pre-decode check for the Capture decode path: the
    JPEG's own SOF dimensions must equal the WCF2 header's
    dimensions for that screen (400x240 or 320x240). Mismatch
    (or no readable SOF) means drop-and-count, never decode --
    on BOTH decode routes, because the check runs before either
    decoder is invoked."""
    return jpeg_sof_dimensions(data) == (width, height)


def jpeg_to_ppm(data):
    """Decode a JPEG payload to the binary PPM bytes Tk's
    PhotoImage eats (the _show_frame display route). Raises
    JpegError like decode_jpeg."""
    from wfastdecode import decode_jpeg_fast   # lazy: wfastdecode
    w, h, rgb = decode_jpeg_fast(data)         # imports wcapture
    return b"P6\n%d %d\n255\n" % (w, h) + rgb


# =====================================================================
# WCF2 framing
# =====================================================================

class Packet(object):
    # t_complete / t_decode_start are observation-only latency
    # stamps (hooks H1/H3, lane S2-M2 PATCH-PROPOSAL): perf_counter
    # values set by the receiver/decode worker, never read by any
    # parsing, validation or display decision.
    __slots__ = ("screen_id", "flags", "counter", "quality",
                 "width", "height", "tick_ms", "payload",
                 "slice_count", "half_res",
                 "t_complete", "t_decode_start")

    def __init__(self, screen_id, flags, counter, quality, width,
                 height, tick_ms, payload, slice_count=8):
        self.screen_id = screen_id
        self.flags = flags
        self.counter = counter
        self.quality = quality
        self.width = width
        self.height = height
        self.tick_ms = tick_ms
        self.payload = payload
        self.slice_count = slice_count
        self.half_res = is_half_res(screen_id, width, height)
        self.t_complete = None
        self.t_decode_start = None

    @property
    def resolution_label(self):
        return resolution_label(self.screen_id, self.width,
                                self.height)


class DesyncError(Exception):
    """A header failed PROTOCOL 2.6 rules 1-6. The stream cannot
    be trusted from here: close and rediscover, never resync."""


def build_packet(screen_id, counter, payload, quality=70, flags=0,
                 tick_ms=0, dims=None):
    """Pack one WCF2 frame packet (header + payload). The mirror
    of the parser; the selftest's fixture generator, and the one
    place the CRC is computed on the way out. `dims` may name the
    screen's half-res size, in which case RES_HALF is set and
    slice_count is 4, exactly as wire.c packs a half-res frame."""
    if dims is None:
        w, h = SCREENS[screen_id]
    else:
        w, h = dims
    half = is_half_res(screen_id, w, h)
    if half:
        flags |= FLAG_RES_HALF
    hdr = bytearray()
    hdr += MAGIC
    hdr += bytes((VERSION, HEADER_LEN, screen_id, flags))
    hdr += struct.pack("<I", counter & 0xFFFFFFFF)
    hdr += bytes((0, 4 if half else 8, quality, 0))
    hdr += struct.pack("<HH", w, h)
    hdr += struct.pack("<I", len(payload))
    hdr += struct.pack("<I", tick_ms & 0xFFFFFFFF)
    hdr += struct.pack("<I", zlib.crc32(payload) & 0xFFFFFFFF)
    assert len(hdr) == HEADER_LEN
    return bytes(hdr) + payload


def parse_header(buf):
    """Validate the 32-byte header at the front of `buf` per
    PROTOCOL 2.6 rules 1-6 (CRC is rule 7, checked on the whole
    packet by the caller). Returns a Packet with an empty payload
    slot, or raises DesyncError. A WCF1 magic gets its own
    message (PROTOCOL 2.10)."""
    if len(buf) < HEADER_LEN:
        raise ValueError("need %d bytes" % HEADER_LEN)
    magic = bytes(buf[0:4])
    if magic == LEGACY_MAGIC:
        raise DesyncError(
            "legacy WCF1 console -- update the console module")
    if magic != MAGIC:
        raise DesyncError("bad magic %r" % (magic,))
    version, hlen, screen_id, flags = buf[4], buf[5], buf[6], buf[7]
    if version != VERSION:
        raise DesyncError("protocol version %d, expected 2" % version)
    if hlen != HEADER_LEN:
        raise DesyncError("header_len %d, expected 32" % hlen)
    if screen_id not in SCREENS:
        raise DesyncError("screen_id %d" % screen_id)
    counter = struct.unpack_from("<I", buf, 8)[0]
    slice_index, slice_count = buf[12], buf[13]
    quality, colour = buf[14], buf[15]
    width, height = struct.unpack_from("<HH", buf, 16)
    payload_len = struct.unpack_from("<I", buf, 20)[0]
    tick_ms = struct.unpack_from("<I", buf, 24)[0]
    crc = struct.unpack_from("<I", buf, 28)[0]
    # Amended rule 4 (half-res amendment SS4, as implemented in
    # lanes/simulator-v2/reference_parser.py and the standalone
    # viewer): exactly four legal (screen, w, h) triples, and the
    # RES_HALF flag must agree with the dimensions -- a mismatch
    # is a rules 1-6 (desync) failure, never a silent rescale.
    if (width, height) not in (SCREENS[screen_id],
                               HALF_SCREENS[screen_id]):
        raise DesyncError("dimensions %dx%d for screen %d"
                          % (width, height, screen_id))
    half = is_half_res(screen_id, width, height)
    if bool(flags & FLAG_RES_HALF) != half:
        raise DesyncError(
            "RES_HALF flag %s inconsistent with dimensions %dx%d"
            % ("set" if flags & FLAG_RES_HALF else "clear",
               width, height))
    if slice_count != (4 if half else 8):
        raise DesyncError("slice_count %d for %dx%d"
                          % (slice_count, width, height))
    if slice_index != 0:
        raise DesyncError("slice_index %d" % slice_index)
    if colour != 0:
        raise DesyncError("colour_format %d" % colour)
    if payload_len > MAX_PAYLOAD:
        raise DesyncError("payload_len %d over the ceiling"
                          % payload_len)
    if payload_len == 0 and not (flags & FLAG_STREAM_END):
        raise DesyncError("zero payload without STREAM_END")
    pkt = Packet(screen_id, flags, counter, quality, width, height,
                 tick_ms, b"", slice_count=slice_count)
    pkt_crc = crc
    return pkt, payload_len, pkt_crc


class StreamParser(object):
    """Buffered WCF2 packet splitter. feed() accepts arbitrary
    chunks (TCP partial reads included); packets() yields whole
    validated packets one at a time. CRC failures yield the
    packet with payload set to None (framing intact, image
    discarded -- PROTOCOL 2.6 rule 7); header failures raise
    DesyncError and the parser is dead from then on."""

    def __init__(self):
        self.buf = bytearray()
        self._pending = None     # (packet, payload_len, crc)

    def feed(self, data):
        self.buf += data

    def packets(self):
        while True:
            if self._pending is None:
                if len(self.buf) < HEADER_LEN:
                    return
                pkt, plen, crc = parse_header(self.buf)
                self._pending = (pkt, plen, crc)
            pkt, plen, crc = self._pending
            if len(self.buf) < HEADER_LEN + plen:
                return
            payload = bytes(self.buf[HEADER_LEN:HEADER_LEN + plen])
            del self.buf[:HEADER_LEN + plen]
            self._pending = None
            # F2-1: the CRC check (PROTOCOL 2.6 rule 7) applies to
            # every packet, empty payloads included: crc32(b"") is
            # 0, so a zero-length packet (e.g. STREAM_END) delivers
            # only when its CRC field is 0, else it CRC-drops like
            # any other packet.
            if zlib.crc32(payload) & 0xFFFFFFFF == crc:
                pkt.payload = payload
            else:
                pkt.payload = None       # corrupt: counted upstream
            yield pkt


# =====================================================================
# The receiver core
# =====================================================================

# UI-facing state words (wtheme.STATE_TABLE vocabulary, so the tab
# paints with the same glyphs as LIVE)
ST_IDLE = "IDLE"
ST_DISCOVERING = "LOADING"
ST_CONNECTING = "LOADING"
ST_STREAMING = "WORKING"
ST_DISCONNECTED = "DISCONNECTED"
ST_MANUAL = "IDLE"
ST_DARK = "DARK"               # G8: the stream was live and has
                               # gone dark (STREAM_END received,
                               # or the frame-age watchdog fired)

# G8 watchdog threshold: the slowest legitimate top-screen rate
# on the ladder is R5's 10 fps, so 5 s of total frame silence is
# ~50 missed top frames -- far beyond any rung's jitter, short
# enough that Nate is not left watching a stale "live" picture.
DARK_AFTER_S = 5.0

DARK_DETAIL = (
    "The picture has gone dark -- the stream stopped sending "
    "frames, so the last picture is no longer live. The Witness "
    "cannot tell why. Capture pauses during game launches. "
    "The console may also have gone to sleep, "
    "switched into DS/DSi mode (which cannot stream), ended the "
    "stream, or the connection may have been lost.")


class CaptureCore(object):
    """Owns the WCF2 connection, its statistics and the decode
    worker. See the module docstring for the thread/queue design."""

    def __init__(self, last_ip="", data_port=DATA_PORT,
                 autoconnect=False):
        self.autoconnect = bool(autoconnect)
        self.events = queue.Queue(maxsize=EVENTS_MAX)
        self.events_dropped = 0
        self.last_ip = last_ip or ""
        self.data_port = int(data_port) or DATA_PORT
        self._lock = threading.RLock()
        self._running = False
        self._manager = None
        self._decoder = None
        self._want = None          # ("auto",) | ("manual", ip) | None
        self._user_stop = False
        self._reconnected_once = False
        # display slots: screen_id -> Packet (newest undecoded)
        self._slots = {}
        self._slots_event = threading.Event()
        # statistics (all under _lock)
        self.state = ST_IDLE
        self.state_detail = "Not connected."
        self.peer = ""             # "ip:port" while connected
        self.how_found = ""
        self.received = {0: 0, 1: 0}        # CRC-valid frames
        self.dropped = {0: 0, 1: 0}         # counter gaps
        self.corrupt = 0                     # CRC failures
        self.decode_failed = 0
        self.display_dropped = 0             # shed by drop-if-busy
        self.bytes_received = 0
        self.quality = {0: None, 1: None}
        self.resolution = {0: None, 1: None}   # honest SS7.2 label
        self.half_res = {0: False, 1: False}   # per-screen scale
        self.config_changed = {0: False, 1: False}
        self._last_counter = {}
        self._last_frame_at = None   # monotonic of last valid frame
        self.decoder_last_path = None  # "pillow" / "pure-python"
        # latency hooks H3/H4 (observation-only): last decode
        # duration, rolling windows for the tab's median readout,
        # and per-screen frame age / tick excess at emit time
        self.decoder_last_ms = None
        self._decode_ms_hist = []      # last 30 decode durations
        self._frame_age_hist = []      # last 30 emit-time ages
        self.frame_age_pc_ms = {0: None, 1: None}
        self.tick_excess_ms = {0: None, 1: None}
        self._tick_ref = {}            # sid -> (t_complete, tick)
        self._tick_rel_min = {}        # sid -> min relative offset
        self._reconnect_cycle = 0      # wsession bounded-backoff
        self._reconnect_at = 0.0       # earliest next auto attempt
        self._pinned_target = None     # R6b: (ip, data_port) of the
                                       # console this session is held
                                       # to (wsession target pin), or
                                       # None while no console has
                                       # been chosen yet -- see
                                       # pinned_target / _set_pin
        self._session_layer = None     # wsession.Session, lazy
        self._persisted_for = ""
        self._rx_times = []                  # (monotonic, bytes)
        # observers of every decoded frame: callables
        # sink(screen_id, jpeg_payload, w, h, rgb). They run on the
        # decode worker thread, so they must be quick and must not
        # touch Tk (the 3DS Capture screen hands frames to its own
        # recorder thread). A sink that raises is ignored.
        self.frame_sinks = []

    # -- lifecycle ---------------------------------------------------

    def start(self):
        with self._lock:
            if self._running:
                return
            self._running = True
            self._decoder = threading.Thread(
                target=self._decode_loop, daemon=True,
                name="wcapture-decode")
            self._manager = threading.Thread(
                target=self._manager_loop, daemon=True,
                name="wcapture-manager")
            self._decoder.start()
            self._manager.start()
            if self.autoconnect:
                # STEPS SS4: launching the app IS the connect
                # request -- no Find click on the happy path
                self._user_stop = False
                self._reconnected_once = False
                self._want = ("auto",)
                self._set_state(ST_DISCOVERING,
                                "Looking for your console...")

    def stop(self):
        with self._lock:
            self._running = False
            self._user_stop = True
            self._want = None
        self._slots_event.set()

    # -- UI requests ---------------------------------------------------

    # -- target pin (R6b: wire R6's wsession pin into this tab) -----
    #
    # Pin lifecycle:
    #   * SET when a session is established to a console: _session()
    #     pins its target, and connect_manual() pins its typed
    #     address up front. The pin is (ip, data_port) -- the same
    #     identity wsession.Session(target=...) holds.
    #   * HELD across automatic reconnects: the internal reconnect
    #     path sets _want directly (never via connect_auto()), and
    #     _discover() honours the pin, so a reconnect can recover
    #     the SAME console or fail -- it can never adopt a
    #     different console that happens to be answering.
    #   * REPLACED by a deliberate manual connect to another
    #     address (connect_manual() always re-pins).
    #   * CLEARED by disconnect() and by connect_auto(): both are
    #     deliberate user actions, and a fresh connect after a
    #     disconnect starts unpinned and pins whatever console it
    #     actually reaches. The pin never traps the user on a dead
    #     console against an explicit action.
    #   * UNSET (None) until a console has been chosen: discovery
    #     then behaves exactly as it did before R6b.

    @property
    def pinned_target(self):
        """(ip, data_port) this session is pinned to, or None."""
        with self._lock:
            return self._pinned_target

    def _set_pin(self, ip, port):
        self._pinned_target = (str(ip), int(port))
        if self._session_layer is not None:
            # keep the session layer's own pin in step (R6)
            self._session_layer.target = self._pinned_target

    def _clear_pin(self):
        self._pinned_target = None
        if self._session_layer is not None:
            self._session_layer.target = None

    def connect_auto(self):
        """Walk the discovery stack (last-known, then sweep).

        A deliberate user action: any existing target pin is
        cleared first, so this is a fresh, unpinned search whose
        result _session() then pins. (Automatic reconnects do NOT
        come through here -- they set _want directly and keep the
        pin.)"""
        with self._lock:
            self._clear_pin()
            self._user_stop = False
            self._reconnected_once = False
            self._want = ("auto",)
            self._set_state(ST_DISCOVERING,
                            "Looking for your console...")

    def connect_manual(self, ip):
        """The always-works floor: a typed IPv4 address, straight
        to CONNECTING on the default data port (PROTOCOL 6.4.6).
        Raises ValueError on a malformed address."""
        if wdiscovery is not None:
            ip, _port, _how = wdiscovery.manual_entry(
                ip, self.data_port, verify=False)
        else:
            import ipaddress
            ip = str(ipaddress.ip_address(str(ip).strip()))
        with self._lock:
            # a deliberate manual choice pins (or re-pins) the
            # session to exactly this console (R6b)
            self._set_pin(ip, self.data_port)
            self._user_stop = False
            self._reconnected_once = False
            self._want = ("manual", ip)
            self._set_state(ST_CONNECTING,
                            "Connecting to %s..." % ip)

    def disconnect(self):
        with self._lock:
            # deliberate user action: the pin goes with the
            # session, so the next connect starts unpinned (R6b)
            self._clear_pin()
            self._user_stop = True
            self._want = None
            self._reconnect_cycle = 0
            self._set_state(ST_IDLE, "Disconnected by you.")

    # -- state / stats -------------------------------------------------

    def _set_state(self, state, detail):
        self.state = state
        self.state_detail = detail
        self._emit(("cap_state", state, detail), droppable=False)

    def _emit(self, ev, droppable=True):
        try:
            self.events.put_nowait(ev)
        except queue.Full:
            if droppable:
                self.events_dropped += 1
                return
            try:
                self.events.get_nowait()     # evict oldest
            except queue.Empty:
                pass
            try:
                self.events.put_nowait(ev)
            except queue.Full:
                self.events_dropped += 1

    def snapshot(self):
        """A plain-dict copy of everything the tab paints. Called
        from the UI poll; cheap and lock-guarded."""
        with self._lock:
            now = time.monotonic()
            window = [(t, b) for (t, b) in self._rx_times
                      if now - t <= 2.0]
            bps = sum(b for _t, b in window) / 2.0 if window else 0.0
            return {
                "state": self.state,
                "detail": self.state_detail,
                "peer": self.peer,
                "pinned": ("" if self._pinned_target is None else
                           "%s:%d" % self._pinned_target),
                "how_found": self.how_found,
                "last_ip": self.last_ip,
                "received": dict(self.received),
                "dropped": dict(self.dropped),
                "corrupt": self.corrupt,
                "decode_failed": self.decode_failed,
                "display_dropped": self.display_dropped,
                "quality": dict(self.quality),
                "resolution": dict(self.resolution),
                "half_res": dict(self.half_res),
                "config_changed": dict(self.config_changed),
                "bytes_per_s": bps,
                "decoder": _decoder_name(),
                "last_frame_age_s": (
                    None if self._last_frame_at is None
                    else now - self._last_frame_at),
                # H3/H4 latency readout data: PC-resident only --
                # decode duration and packet-complete -> emitted
                # age, measured on this PC; never console or
                # network latency. Medians are over the rolling
                # last-30-frames window.
                "decoder_last_ms": self.decoder_last_ms,
                "decoder_median_ms": _median(self._decode_ms_hist),
                "frame_age_last_ms": (
                    self._frame_age_hist[-1]
                    if self._frame_age_hist else None),
                "frame_age_median_ms": _median(self._frame_age_hist),
                "frame_age_pc_ms": dict(self.frame_age_pc_ms),
                "tick_excess_ms": dict(self.tick_excess_ms),
            }

    def tick(self, now):
        """Housekeeping from the UI poll (the wcore pattern):
        prune the rate window, and run the G8 frame-age watchdog:
        a stream that was live and then silent for DARK_AFTER_S
        stops being presented as live."""
        with self._lock:
            self._rx_times = [(t, b) for (t, b) in self._rx_times
                               if now - t <= 2.0]
            if self.state == ST_STREAMING \
                    and self._last_frame_at is not None \
                    and now - self._last_frame_at > DARK_AFTER_S:
                self._set_state(ST_DARK, DARK_DETAIL)

    # -- packet intake (socket loop AND headless tests) ----------------

    def _note_packet(self, pkt):
        """Book-keeping for one validated packet. Returns True
        when the packet is a displayable frame to hand to the
        decode slot."""
        with self._lock:
            self.bytes_received += HEADER_LEN + len(pkt.payload or b"")
            self._rx_times.append(
                (time.monotonic(), HEADER_LEN + len(pkt.payload or b"")))
            if pkt.payload is None:
                self.corrupt += 1
                # F-3 (lane C1): the frame ARRIVED -- framing was
                # intact, only its payload was damaged -- so its
                # counter is spent. Updating _last_counter here
                # stops the next good frame from showing a phantom
                # gap for a frame already counted as corrupt.
                self._last_counter[pkt.screen_id] = pkt.counter
                return False
            if pkt.flags & FLAG_STREAM_END:
                return False
            sid = pkt.screen_id
            last = self._last_counter.get(sid)
            if last is not None:
                gap = (pkt.counter - last - 1) & 0xFFFFFFFF
                if gap <= 0x7FFFFFFF:
                    self.dropped[sid] += gap
                # else: counter reset / desync of the counter
                # itself -- not a drop avalanche (PROTOCOL 2.5)
            self._last_counter[sid] = pkt.counter
            if pkt.t_complete is not None:
                # H4: capture_tick-relative arrival excess
                # (LATENCY.md SS2): rel = elapsed PC time since
                # this screen's first frame minus the console
                # tick's own elapsed; excess is rel above its
                # running minimum. Relative jitter only -- it
                # says nothing about absolute latency.
                ref = self._tick_ref.get(sid)
                if ref is None:
                    self._tick_ref[sid] = (pkt.t_complete,
                                           pkt.tick_ms)
                    self._tick_rel_min[sid] = 0.0
                    self.tick_excess_ms[sid] = 0.0
                else:
                    dtick = ((pkt.tick_ms - ref[1]) & 0xFFFFFFFF) \
                        / 1000.0
                    if dtick <= 86400.0:   # wrap/reset guard
                        rel = (pkt.t_complete - ref[0]) - dtick
                        if rel < self._tick_rel_min[sid]:
                            self._tick_rel_min[sid] = rel
                        self.tick_excess_ms[sid] = \
                            (rel - self._tick_rel_min[sid]) * 1000.0
            self._last_frame_at = time.monotonic()
            self._reconnect_cycle = 0
            self.received[sid] += 1
            self.quality[sid] = pkt.quality
            self.resolution[sid] = pkt.resolution_label
            self.half_res[sid] = pkt.half_res
            if pkt.flags & FLAG_CONFIG_CHANGED:
                self.config_changed[sid] = True
            if self.state == ST_DARK:
                # frames are flowing again after a dark spell
                self._set_state(ST_STREAMING,
                                "Connected to %s (found by %s)."
                                % (self.peer, self.how_found))
            if self._persisted_for != self.peer:
                self._persisted_for = self.peer
                ip = self.peer.rsplit(":", 1)[0] if self.peer else ""
                if ip:
                    self.last_ip = ip
                    self._note_session_frame(ip)
                    self._emit(("cap_persist", ip), droppable=False)
            return True

    def _note_session_frame(self, ip):
        """Identity gating via the session layer (wsession,
        FIX-SESSION): the first CRC-valid frame from a peer is
        proof (b) of the identity rule, and wsession's
        note_valid_frame is the single gated persistence site.
        Best-effort by design: a failure here must never touch
        the stream, so everything is guarded."""
        try:
            import wsession
            if self._session_layer is None:
                state_path = os.path.join(
                    os.path.dirname(os.path.abspath(__file__)),
                    "discovery-state.json")
                # R6b: the session layer carries the same target
                # pin as this tab, so its reconnects are held to
                # the chosen console too (R6).
                self._session_layer = wsession.Session(
                    state_path=state_path,
                    target=self._pinned_target)
            elif self._session_layer.target != self._pinned_target:
                self._session_layer.target = self._pinned_target
            port = self.data_port
            if ":" in self.peer:
                try:
                    port = int(self.peer.rsplit(":", 1)[1])
                except ValueError:
                    pass
            info = wsession.ConsoleInfo(
                ip, port, None,
                wdiscovery.HOW_MANUAL if wdiscovery is not None
                else "manual",
                verified=False)
            self._session_layer.note_valid_frame(info)
        except ImportError:
            pass      # wsession is an optional part of the full app
        except Exception:
            # never let persistence touch the stream -- but do leave a
            # trace instead of failing silently
            _log.debug("session-layer note failed", exc_info=True)

    def feed_bytes(self, data, parser=None):
        """Headless intake: run bytes through a StreamParser and
        the same book-keeping the socket loop uses. Returns the
        parser (pass it back for a continuing stream). Raises
        DesyncError like the socket path does. Used by the
        selftest; the socket loop below uses the identical code
        path inline so partial reads behave the same."""
        parser = parser or StreamParser()
        parser.feed(data)
        for pkt in parser.packets():
            pkt.t_complete = time.perf_counter()   # H1 stamp
            if self._note_packet(pkt):
                self._offer_frame(pkt)
            elif pkt.payload is not None \
                    and pkt.flags & FLAG_STREAM_END:
                # F-W1 (lane S5-VIEWER-CHAIN): only a CRC-VALID
                # STREAM_END is a clean end. A corrupt one was
                # already counted corrupt by _note_packet; it
                # must not be presented as the console ending
                # the stream.
                with self._lock:
                    self._set_state(
                        ST_DARK,
                        "The console ended the stream, so the "
                        "picture has gone dark -- the last picture "
                        "is no longer live.")
        return parser

    def _offer_frame(self, pkt):
        with self._lock:
            if pkt.screen_id in self._slots:
                # a newer frame replaces an undecoded one: that IS
                # the drop-if-busy shed, counted, never silent
                self.display_dropped += 1
            self._slots[pkt.screen_id] = pkt
        self._slots_event.set()

    # -- decode worker ---------------------------------------------------

    def _decode_loop(self):
        # lazy import per IMPL.md: wfastdecode imports wcapture,
        # so wcapture must not import it at top level (circular)
        try:
            from wfastdecode import decode_with_path
        except Exception:
            decode_with_path = None
        while True:
            self._slots_event.wait(0.25)
            self._slots_event.clear()
            while True:
                with self._lock:
                    if not self._slots:
                        break
                    # newest screen first is arbitrary; take any --
                    # one frame per pass, then re-check for newer
                    sid = next(iter(self._slots))
                    pkt = self._slots.pop(sid)
                    stale = sid in self._slots
                if stale:
                    with self._lock:
                        self.display_dropped += 1
                    continue
                pkt.t_decode_start = time.perf_counter()   # H3
                if not frame_dimensions_ok(pkt.payload, pkt.width,
                                           pkt.height):
                    # F-2: SOF dims disagree with the WCF2 header
                    # -- drop-and-count, never decode, either route
                    with self._lock:
                        self.decode_failed += 1
                    continue
                try:
                    if decode_with_path is not None:
                        w, h, rgb, _path = decode_with_path(
                            pkt.payload)
                        with self._lock:
                            self.decoder_last_path = _path
                    else:
                        w, h, rgb = decode_jpeg(pkt.payload)
                except JpegError:
                    with self._lock:
                        self.decode_failed += 1
                    continue
                except Exception:
                    with self._lock:
                        self.decode_failed += 1
                    continue
                # H3/H4: record the decode duration and this
                # frame's PC-resident age at emit (packet-complete
                # -> decoded, this PC only), then emit with the
                # frame's own counter/tick (H2).
                _t_done = time.perf_counter()
                with self._lock:
                    if pkt.t_decode_start is not None:
                        self.decoder_last_ms = (
                            _t_done - pkt.t_decode_start) * 1000.0
                        self._decode_ms_hist.append(
                            self.decoder_last_ms)
                        del self._decode_ms_hist[:-30]
                    if pkt.t_complete is not None:
                        _age = (_t_done - pkt.t_complete) * 1000.0
                        self.frame_age_pc_ms[pkt.screen_id] = _age
                        self._frame_age_hist.append(_age)
                        del self._frame_age_hist[:-30]
                for _sink in list(self.frame_sinks):
                    try:
                        _sink(pkt.screen_id, pkt.payload, w, h, rgb)
                    except Exception:
                        _log.debug("frame sink failed", exc_info=True)
                self._emit(("cap_frame", pkt.screen_id, pkt.counter,
                            pkt.tick_ms, w, h, rgb), droppable=True)
            with self._lock:
                if not self._running and not self._slots:
                    return

    # -- manager thread: discovery + connect + receive -------------------

    def _manager_loop(self):
        while True:
            with self._lock:
                if not self._running:
                    return
                want = self._want
                if want is not None and want[0] == "auto" \
                        and time.monotonic() < self._reconnect_at:
                    want = None      # bounded backoff still running
            if want is None:
                time.sleep(0.1)
                continue
            with self._lock:
                self._want = None
            try:
                if want[0] == "manual":
                    target = (want[1], self.data_port, "manual")
                else:
                    target = self._discover()
            except Exception as exc:
                with self._lock:
                    self._set_state(
                        ST_MANUAL,
                        "Discovery hit a problem (%s). Type the "
                        "console's IP address to connect directly."
                        % exc)
                continue
            if target is None:
                with self._lock:
                    self._set_state(
                        ST_MANUAL,
                        "No console answered. Check the console is "
                        "on the same Wi-Fi, or type its IP address.")
                    if self._reconnect_cycle > 0:
                        # F-W2: a failed attempt inside a
                        # reconnect sequence re-arms the next
                        # bounded cycle instead of ending it
                        self._schedule_reconnect()
                continue
            self._session(target)

    def _discover(self):
        """The PROTOCOL 6.4 stack, via the vendored wdiscovery
        module: last-known (probe-verified), then the unicast
        sweep. Returns (ip, port, how) or None. When the session
        is pinned (R6b, see the pin lifecycle at connect_auto),
        the walk is the pinned console alone and nothing else can
        be returned. Persistence is
        deliberately OFF here -- last-known is only earned by a
        CRC-valid frame (6.4.4), and _note_packet emits that."""
        if wdiscovery is None:
            return None
        with self._lock:
            pin = self._pinned_target
        if pin is not None:
            # R6b pinned walk: ONLY the pinned console may answer
            # for this session. Probe it alone (wdiscovery.probe
            # never knocks on any other host); if it does not prove
            # itself at the pinned (ip, port), there is no console
            # for this session -- the sweep is never consulted, so
            # no other answering console can be adopted.
            hit = wdiscovery.probe(pin[0], pin[1])
            if hit is not None and (hit[0], hit[1]) == pin:
                return (hit[0], hit[1], "last-known")
            return None
        if self.last_ip:
            with self._lock:
                self._set_state(ST_DISCOVERING,
                                "Trying %s first..." % self.last_ip)
            hit = wdiscovery.probe(self.last_ip, self.data_port)
            if hit is not None:
                return (hit[0], hit[1], "last-known")
        with self._lock:
            self._set_state(ST_DISCOVERING,
                            "Sweeping your network for the console...")
        # a state path that does not exist: find_console's own
        # last-known step finds nothing there, so the sweep is
        # the whole walk, and nothing is persisted by it
        state_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            ".wcapture-discovery-none.json")
        return wdiscovery.find_console(state_path=state_path,
                                       persist=False)

    def _session(self, target):
        ip, port, how = target
        with self._lock:
            # R6b: establishing a session to a console pins this
            # tab (and, via _note_session_frame, the wsession
            # layer) to that console for the life of the session.
            self._set_pin(ip, port)
            self.how_found = how
            self._set_state(ST_CONNECTING,
                            "Connecting to %s:%d..." % (ip, port))
        sock = None
        try:
            sock = socket.create_connection(
                (ip, port), timeout=CONNECT_TIMEOUT_S)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(0.25)
        except OSError as exc:
            with self._lock:
                self._set_state(
                    ST_MANUAL,
                    "Could not connect to %s:%d (%s). Type the "
                    "address to try again." % (ip, port, exc))
                if self._reconnect_cycle > 0:
                    # F-W2: same re-arm as a failed discovery --
                    # a connect failure mid-sequence is a spent
                    # cycle, not the end of the sequence
                    self._schedule_reconnect()
            return
        parser = StreamParser()
        with self._lock:
            self.peer = "%s:%d" % (ip, port)
            self._persisted_for = ""
            self._last_counter = {}
            # Per-session timing state. A stale _last_frame_at made the
            # G8 watchdog flip a fresh reconnect straight to DARK (the
            # last frame of the PREVIOUS session was >5 s old), and a
            # stale tick reference poisoned tick_excess_ms for good
            # after a console reboot (its tick_ms restarts near zero).
            self._last_frame_at = None
            self._tick_ref = {}
            self._tick_rel_min = {}
            self.tick_excess_ms = {0: None, 1: None}
            self._set_state(ST_STREAMING,
                            "Connected to %s (found by %s)."
                            % (ip, how))
        ended_cleanly = False
        try:
            while True:
                with self._lock:
                    if not self._running or self._user_stop:
                        break
                    if self._want is not None:
                        break        # a new connect request wins
                try:
                    data = sock.recv(RECV_CHUNK)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not data:
                    break            # EOF: console closed
                try:
                    parser.feed(data)
                    for pkt in parser.packets():
                        pkt.t_complete = time.perf_counter()  # H1
                        if pkt.flags & FLAG_STREAM_END \
                                and pkt.payload is not None:
                            # F-W1: a CRC-valid STREAM_END only;
                            # a corrupt one falls through to
                            # _note_packet and is counted corrupt
                            ended_cleanly = True
                            raise _StreamEnd()
                        if self._note_packet(pkt):
                            self._offer_frame(pkt)
                except _StreamEnd:
                    break
        except DesyncError as exc:
            with self._lock:
                self._set_state(
                    ST_DISCONNECTED,
                    "The stream stopped making sense (%s) -- "
                    "connection closed, as the protocol requires."
                    % exc)
            self._close_sock(sock)
            self._after_disconnect()
            return
        self._close_sock(sock)
        with self._lock:
            self.peer = ""
            if self._user_stop or not self._running:
                self._set_state(ST_IDLE, "Disconnected.")
            elif ended_cleanly:
                self._set_state(
                    ST_DARK,
                    "The console ended the stream, so the picture "
                    "has gone dark -- the last picture is no "
                    "longer live.")
            else:
                self._set_state(ST_DISCONNECTED,
                                "The console disconnected.")
        self._after_disconnect()

    @staticmethod
    def _close_sock(sock):
        try:
            sock.close()
        except OSError:
            pass

    def _after_disconnect(self):
        """Auto-reconnect with bounded backoff (PROTOCOL 6.4.5 as
        implemented by the session layer, FIX-SESSION): at most
        SessionConfig.max_reconnect_cycles attempts, delays
        doubling from backoff_base_s capped at backoff_cap_s,
        then stop -- the manual floor remains, auto-retry stops.
        No infinite loop. (This supersedes the old one-reconnect
        rule; Disconnect stays manual and final until the user
        asks again.) The retry goes through _discover() with the
        R6b target pin still set -- this method deliberately does
        NOT clear it -- so a retry can only recover the console
        the session was established to."""
        self._schedule_reconnect()

    def _schedule_reconnect(self):
        """Arm one bounded auto-reconnect attempt (the body of
        _after_disconnect, factored out for F-W2). Returns True
        when an attempt was armed.

        F-W2 (lane S5-VIEWER-CHAIN): before this fix, a FAILED
        discovery during a reconnect sequence consumed the armed
        attempt and nothing re-armed the next one -- the cycle
        counter only advanced when a session connected and then
        dropped, so a console that was merely slow to come back
        (off, rebooting) burned exactly one of the five cycles
        and auto-reconnect silently stopped, contradicting the
        bounded-backoff design above. _manager_loop and the
        _session connect-failure path now re-arm through here
        after a failed attempt, so each discovery cycle counts
        against max_reconnect_cycles and the sequence still
        stops, bounded, at the cap."""
        try:
            import wsession
            cfg = wsession.SessionConfig()
            max_cycles = cfg.max_reconnect_cycles
            delay = (cfg.backoff_delay(max(0, self._reconnect_cycle - 1))
                     if self._reconnect_cycle else 0.0)
        except Exception:
            max_cycles, delay = 5, 0.0
        with self._lock:
            if self._user_stop or not self._running:
                return False
            if self._want is not None:
                return False
            if not self.last_ip and self._pinned_target is None:
                return False
            # While viewing, keep retrying the established target only.
            # Hold the backoff at its cap, and always respect manual Stop.
            if (getattr(self, "game_mode", False) and self._pinned_target
                    and max_cycles > 0 and self._reconnect_cycle >= max_cycles):
                self._reconnect_cycle = max_cycles - 1
                delay = max(5., delay)
            if self._reconnect_cycle >= max_cycles:
                self._set_state(
                    ST_MANUAL,
                    "The connection was lost and automatic "
                    "reconnect has stopped after %d tries. Find "
                    "your console, or type its IP address."
                    % max_cycles)
                return False
            self._reconnect_cycle += 1
            self._reconnected_once = True
            self._reconnect_at = time.monotonic() + delay
            self._want = ("auto",)
            return True


def _median(vals):
    """Median of a list of floats, or None when empty."""
    if not vals:
        return None
    s = sorted(vals)
    n = len(s)
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


def _decoder_name():
    """Which JPEG decoder is live ("pillow" / "pure-python"),
    for the tab's stats line. Lazy import: wfastdecode imports
    this module, so the import cannot happen at top level."""
    try:
        import wfastdecode
        return wfastdecode.DECODER_NAME
    except Exception:
        return "pure-python"


class _StreamEnd(Exception):
    pass
