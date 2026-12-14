#!/usr/bin/env python3
"""reference_parser.py -- INDEPENDENT WCF2 reference parser.

Written directly from docs/PROTOCOL.md (plus the half-res amendment,
docs/PROTOCOL-AMENDMENT-HALFRES.md SS4) as a separate implementation from console_simulator2.py:
it shares no code with the emitter (no imports from it, field offsets
taken from SS2.3's table and coded as explicit byte slices below), so
the selftest's agreement between the two is evidence, not tautology.

Implements:
  * SS2.6 receiver validation, rules 1-7, in order. A rules 1-6
    failure raises DesyncError (the viewer MUST close and re-enter
    discovery; no byte-scanning resync). A rule 7 (CRC) failure is
    reported on the frame (crc_ok False) and framing continues.
  * SS2.5 wrapping counter-gap computation.
  * SS2.7 CRC-32 (zlib crc32) + the spec test vector.
  * SS2.8 worked header example, as a parse target.
  * SS6.1/SS6.2 discovery probe construction and response validation.

Standard library only.
"""

import struct
import zlib

# ---- constants straight from the spec -------------------------------
MAGIC = b"WCF2"                    # SS2.3 offset 0
VERSION = 2                        # SS2.3 offset 4
HEADER_LEN = 32                    # SS2.3 offset 5
MAX_PAYLOAD = 163840               # SS2.3 / SS3.3
SCREEN_DIMS = {0: (400, 240),      # SS2.3 offset 6 / 16 / 18
               1: (320, 240)}
FLAG_DROP_BEFORE = 0x01            # SS2.4 bit 0
FLAG_CONFIG_CHANGED = 0x02         # SS2.4 bit 1
FLAG_STREAM_END = 0x04             # SS2.4 bit 2
FLAG_RES_HALF = 0x08               # amendment SS4: bit 3
HALF_DIMS = {0: (200, 120),        # amendment SS4: the two half-res
             1: (160, 120)}        # (w, h) pairs, one per screen
SLICES_FULL = 8                    # SS3.1: 240 lines in 32-line slices
SLICES_HALF = 4                    # amendment SS5: 120 = 32+32+32+24

DISCOVERY_PORT = 39734             # SS6
PROBE_MAGIC = b"WCFP?"             # SS6.1
RESPONSE_MAGIC = b"WCFP!"          # SS6.1


def is_half_res(screen_id, width, height):
    """True iff (screen, w, h) is that screen's half-res triple."""
    return HALF_DIMS.get(screen_id) == (width, height)


class DesyncError(Exception):
    """SS2.6 rules 1-6 failure: close the connection, re-discover."""


def crc32(data):
    """SS2.7: IEEE CRC-32, exactly zlib's crc32()."""
    return zlib.crc32(data) & 0xFFFFFFFF


def check_crc_test_vector():
    """SS2.7 test vector: crc32("123456789") == 0xCBF43926."""
    return crc32(b"123456789") == 0xCBF43926


class Frame:
    __slots__ = ("raw_header", "screen_id", "flags", "frame_counter",
                 "slice_index", "slice_count", "quality",
                 "colour_format", "width", "height", "payload_len",
                 "capture_tick_ms", "payload_crc32", "payload",
                 "crc_ok")

    def __repr__(self):
        return (f"Frame(screen={self.screen_id} "
                f"counter={self.frame_counter} flags=0x{self.flags:02x} "
                f"q={self.quality} payload={self.payload_len}B "
                f"crc_ok={self.crc_ok})")


def parse_header(raw):
    """Validate one 32-byte header per SS2.6 rules 1-6 (payload_len is
    returned; the payload itself is checked by parse_packet's rule 7).
    Field extraction uses the explicit offsets of SS2.3's table."""
    if len(raw) != HEADER_LEN:
        raise DesyncError(f"header is {len(raw)} bytes, need 32")
    frame = Frame()
    frame.raw_header = raw
    # rule 1: magic, offset 0, 4 bytes
    if raw[0:4] != MAGIC:
        raise DesyncError(f"bad magic {raw[0:4]!r}")
    # rule 2: version, offset 4
    if raw[4] != VERSION:
        raise DesyncError(f"version {raw[4]} != 2")
    # rule 3: header_len, offset 5
    if raw[5] != HEADER_LEN:
        raise DesyncError(f"header_len {raw[5]} != 32")
    frame.screen_id = raw[6]                       # offset 6
    frame.flags = raw[7]                           # offset 7
    frame.frame_counter = struct.unpack_from("<I", raw, 8)[0]
    frame.slice_index = raw[12]                    # offset 12
    frame.slice_count = raw[13]                    # offset 13
    frame.quality = raw[14]                        # offset 14
    frame.colour_format = raw[15]                  # offset 15
    frame.width = struct.unpack_from("<H", raw, 16)[0]
    frame.height = struct.unpack_from("<H", raw, 18)[0]
    frame.payload_len = struct.unpack_from("<I", raw, 20)[0]
    frame.capture_tick_ms = struct.unpack_from("<I", raw, 24)[0]
    frame.payload_crc32 = struct.unpack_from("<I", raw, 28)[0]
    # rule 4 (as amended, SS4): screen_id, then exactly one of the
    # screen's two legal (w, h) pairs, with RES_HALF set iff half-res
    # and slice_count matching the scale.
    if frame.screen_id not in SCREEN_DIMS:
        raise DesyncError(f"screen_id {frame.screen_id} not in {{0, 1}}")
    dims = (frame.width, frame.height)
    half = is_half_res(frame.screen_id, frame.width, frame.height)
    if not half and dims != SCREEN_DIMS[frame.screen_id]:
        raise DesyncError(
            f"dims {frame.width}x{frame.height} do not match screen "
            f"{frame.screen_id} pinned {SCREEN_DIMS[frame.screen_id]} "
            f"or half {HALF_DIMS[frame.screen_id]}")
    if bool(frame.flags & FLAG_RES_HALF) != half:
        raise DesyncError(
            f"RES_HALF {'set' if frame.flags & FLAG_RES_HALF else 'clear'}"
            f" inconsistent with {frame.width}x{frame.height}")
    if frame.slice_count != (SLICES_HALF if half else SLICES_FULL):
        raise DesyncError(
            f"slice_count {frame.slice_count} for "
            f"{frame.width}x{frame.height}")
    # rule 5: slice_index and colour_format
    if frame.slice_index != 0:
        raise DesyncError(f"slice_index {frame.slice_index} != 0")
    if frame.colour_format != 0:
        raise DesyncError(f"colour_format {frame.colour_format} != 0")
    # rule 6: payload_len bounds; zero only with STREAM_END
    if frame.payload_len > MAX_PAYLOAD:
        raise DesyncError(
            f"payload_len {frame.payload_len} > {MAX_PAYLOAD}")
    if frame.payload_len == 0 and not (frame.flags & FLAG_STREAM_END):
        raise DesyncError("payload_len 0 without STREAM_END flag")
    return frame


def parse_packet(raw_header, payload):
    """Full SS2.6 validation of one packet. Rule 7 (CRC) does not
    raise: the frame is returned with crc_ok set, per SS2.6's
    asymmetric failure handling."""
    frame = parse_header(raw_header)
    if len(payload) != frame.payload_len:
        raise DesyncError(
            f"payload is {len(payload)} bytes, header says "
            f"{frame.payload_len}")
    frame.payload = payload
    frame.crc_ok = (frame.payload_len == 0 and frame.payload_crc32 == 0) \
        or crc32(payload) == frame.payload_crc32
    return frame


def repack_header(frame):
    """Re-serialise a parsed frame's fields, byte by byte per SS2.3.
    The selftest compares this against the raw bytes the emitter put
    on the wire -- a byte-for-byte header check that does not reuse
    the emitter's packing code."""
    out = bytearray()
    out += MAGIC
    out.append(VERSION)
    out.append(HEADER_LEN)
    out.append(frame.screen_id)
    out.append(frame.flags)
    out += struct.pack("<I", frame.frame_counter)
    out.append(frame.slice_index)
    out.append(frame.slice_count)
    out.append(frame.quality)
    out.append(frame.colour_format)
    out += struct.pack("<H", frame.width)
    out += struct.pack("<H", frame.height)
    out += struct.pack("<I", frame.payload_len)
    out += struct.pack("<I", frame.capture_tick_ms)
    out += struct.pack("<I", frame.payload_crc32)
    assert len(out) == HEADER_LEN
    return bytes(out)


def counter_gap(received, last_received):
    """SS2.5: gap = (received - last_received - 1) mod 2^32; a gap
    greater than 2^31 means counter reset / desync (returns None)."""
    gap = (received - last_received - 1) & 0xFFFFFFFF
    return None if gap > 0x7FFFFFFF else gap


# ---- SS2.8 worked example --------------------------------------------
WORKED_EXAMPLE_HEX = (
    "57 43 46 32 02 20 00 00 01 00 00 00 00 08 50 00 "
    "90 01 F0 00 09 00 00 00 E8 03 00 00 26 39 F4 CB")


def check_worked_example():
    """Parse the spec's worked 32-byte header (SS2.8) with payload
    "123456789" and verify every field the spec states."""
    raw = bytes(int(x, 16) for x in WORKED_EXAMPLE_HEX.split())
    if len(raw) != 32:
        return False
    frame = parse_packet(raw, b"123456789")
    return (frame.screen_id == 0 and frame.flags == 0
            and frame.frame_counter == 1 and frame.slice_index == 0
            and frame.slice_count == 8 and frame.quality == 80
            and frame.colour_format == 0 and frame.width == 400
            and frame.height == 240 and frame.payload_len == 9
            and frame.capture_tick_ms == 1000
            and frame.payload_crc32 == 0xCBF43926 and frame.crc_ok
            and repack_header(frame) == raw)


# ---- discovery (SS6) ---------------------------------------------------

def build_probe(nonce):
    """SS6.1 probe: exactly 9 bytes, "WCFP?" + 4 nonce bytes.
    SS6.3: the nonce is a fresh 32-bit value written LE (the console
    echoes it verbatim, so this choice is view-internal)."""
    if not 0 <= nonce <= 0xFFFFFFFF:
        raise ValueError("nonce must be a 32-bit value")
    return PROBE_MAGIC + struct.pack("<I", nonce)


def validate_response(data, nonce):
    """SS6.2 validity: length exactly 12, magic "WCFP!", nonce echo
    byte-equal to the outstanding round's nonce, advertised port
    != 0, version == 2. Returns (port, version) or raises ValueError
    with the reason."""
    if len(data) != 12:
        raise ValueError(f"response length {len(data)} != 12")
    if data[0:5] != RESPONSE_MAGIC:
        raise ValueError(f"bad response magic {data[0:5]!r}")
    if data[5:9] != struct.pack("<I", nonce):
        raise ValueError("nonce echo mismatch")
    port = struct.unpack_from("<H", data, 9)[0]
    version = data[11]
    if port == 0:
        raise ValueError("advertised port is 0")
    if version != VERSION:
        raise ValueError(f"protocol version {version} != 2")
    return port, version


# ---- stream reading ----------------------------------------------------

def recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("peer closed the connection")
        buf += chunk
    return bytes(buf)


def read_frame(sock):
    """Read one packet off a connected data socket per SS2: 32-byte
    header, then exactly payload_len payload bytes."""
    raw = recv_exact(sock, HEADER_LEN)
    frame = parse_header(raw)
    payload = recv_exact(sock, frame.payload_len) \
        if frame.payload_len else b""
    return parse_packet(raw, payload)
