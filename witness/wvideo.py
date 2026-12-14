"""THE WITNESS -- protocol v3 live view (video mode), receiver side.

Design: ../LIVE-VIEW-DESIGN.md; wire format:
programme-support/witness-protocol.md section 7. No Tkinter here --
the selftest exercises all of it headless.

Why this family exists: the v2 stills are whole-frame-or-nothing
over broadcast UDP, and on Nate's LAN a 35-chunk broadcast frame
effectively never survives (Sam B32: the console sent 374 frames
with chunkfail=0 and the app assembled ZERO). Video mode is built
so loss degrades it instead of killing it:

  * frames are TILE DELTAS against the last frame the receiver
    ACKed -- a lost tile still differs from the ACKed base, so it
    is simply sent again inside the next frame's delta. No
    retransmit timers, no retained chunk window on the console:
    one retained frame there, one here.
  * the receiver composites whatever tiles DID arrive onto its
    copy of the base and shows that at a short deadline -- a
    partial frame is a slightly stale picture for 200 ms, never
    a black pane and never a stall. Only COMPLETE frames advance
    the ACK base.
  * keyframes (full frames in tile order) bootstrap the stream
    and resync it: on entering live mode, on base mismatch, and
    on the console's own cadence.

The console-side budget this design is specced against (design
doc section 1) is Nate's hard constraint -- the witness must stay
tiny and can never get in the game's way. Everything on this side
of the wire is the PC's problem and costs the console nothing.
"""

import datetime
import json
import os

import wframes

# Spec geometry (protocol section 7.2). One size on purpose: the
# console's transfer path already produces 200x120 for stills, and
# a second geometry would be a second code path on the console.
VIDEO_W = 200
VIDEO_H = 120
TILE_W = 20           # px per tile, horizontally
TILE_H = 10           # px per tile, vertically
TILE_BYTES = TILE_W * TILE_H * 2      # RGB565: 400
FRAME_BYTES = VIDEO_W * VIDEO_H * 2   # 48,000
COLS = VIDEO_W // TILE_W              # 10
ROWS = VIDEO_H // TILE_H              # 12
NTILES = COLS * ROWS                  # 120

DISPLAY_DEADLINE_S = 0.15   # a pending frame is shown (partial if
                            # need be) this long after its header,
                            # or when the next header lands
PENDING_TIMEOUT_S = 2.0     # a pending frame older than this is
                            # abandoned, never composited late


def parse_tile_map(text, ntiles=NTILES):
    """The header's map= field: hex bitmap over the tile grid,
    bit i (byte i//8, bit i%8, LSB first) set = tile i is in the
    stream. Returns the ordered list of tile indices, or None if
    the field is malformed -- a lying header must not take the
    assembler down with it."""
    if not text:
        return None
    try:
        raw = bytes.fromhex(text)
    except ValueError:
        return None
    if len(raw) * 8 < ntiles:
        return None
    out = []
    for i in range(ntiles):
        if raw[i // 8] >> (i % 8) & 1:
            out.append(i)
    return out


class VidFrame(object):
    """One displayed video frame: the composited picture plus the
    bookkeeping the UI and the recorder need. `complete` is True
    only when every tile of the delta arrived -- only complete
    frames advance the ACK base."""

    def __init__(self, tag, frame_id, w, h, data, t_console,
                 rx_wall, complete):
        self.tag = tag
        self.frame_id = frame_id
        self.w = w
        self.h = h
        self.fmt = "RGB565"
        self.data = data
        self.t_console = t_console
        self.rx_wall = rx_wall
        self.complete = complete

    def __repr__(self):
        return "<VidFrame %s #%s %dx%d %s>" % (
            self.tag, self.frame_id, self.w, self.h,
            "complete" if self.complete else "partial")


class _VidPending(object):
    def __init__(self, frame_id, key, base, tiles, total, t_console,
                 now):
        self.frame_id = frame_id
        self.key = key
        self.base = base
        self.tiles = tiles            # tile indices, stream order
        self.total = total            # tile-stream bytes expected
        self.t_console = t_console
        self.created = now
        self.buf = bytearray(total)
        self.ranges = []              # (off, end) chunk spans seen

    def feed(self, off, payload):
        end = min(off + len(payload), self.total)
        if off >= self.total or end <= off:
            return
        self.buf[off:end] = payload[:end - off]
        self.ranges.append((off, end))

    def _covered(self, start, end):
        """Is [start, end) fully covered by the received ranges?"""
        cur = start
        for a, b in sorted(self.ranges):
            if a > cur:
                return False
            cur = max(cur, b)
            if cur >= end:
                return True
        return cur >= end

    def tile_complete(self, ordinal):
        return self._covered(ordinal * TILE_BYTES,
                             (ordinal + 1) * TILE_BYTES)

    def complete(self):
        return self.total > 0 and self._covered(0, self.total)


def _composite(base, pending):
    """Apply a pending frame's complete tiles onto `base` (bytes
    of FRAME_BYTES, or None -> black). Returns the new picture."""
    out = bytearray(base if base is not None
                    else bytes(FRAME_BYTES))
    stream = pending.buf
    for ordinal, tile in enumerate(pending.tiles):
        if not pending.tile_complete(ordinal):
            continue
        src0 = ordinal * TILE_BYTES
        col = (tile % COLS) * TILE_W
        row = (tile // COLS) * TILE_H
        for r in range(TILE_H):
            s = src0 + r * TILE_W * 2
            d = ((row + r) * VIDEO_W + col) * 2
            out[d:d + TILE_W * 2] = stream[s:s + TILE_W * 2]
    return bytes(out)


class _TagVideo(object):
    def __init__(self):
        self.base = None          # bytes of the last ACKed frame
        self.acked_id = None      # its frame id
        self.pending = None       # _VidPending in flight
        self.mismatch = 0         # deltas refused (wrong base)


class VideoAssembler(object):
    """Per-tag tile-delta reassembly with partial display. All
    methods return a list of VidFrames that became displayable."""

    def __init__(self, deadline=DISPLAY_DEADLINE_S,
                 timeout=PENDING_TIMEOUT_S):
        self.deadline = deadline
        self.timeout = timeout
        self.tags = {}

    def _st(self, tag):
        st = self.tags.get(tag)
        if st is None:
            st = self.tags[tag] = _TagVideo()
        return st

    def acked_id(self, tag):
        st = self.tags.get(tag)
        return st.acked_id if st is not None else None

    def has_base(self, tag):
        st = self.tags.get(tag)
        return st is not None and st.base is not None

    def feed_header(self, tag, fields, now):
        out = []
        st = self._st(tag)
        if st.pending is not None:
            out += self._flush(tag, now)
        try:
            frame_id = int(fields["frame"])
            w = int(fields["w"])
            h = int(fields["h"])
            total = int(fields["bytes"])
        except (KeyError, ValueError):
            return out
        if (w, h) != (VIDEO_W, VIDEO_H):
            return out          # video is one geometry, by spec
        if total <= 0 or total > FRAME_BYTES:
            return out          # malformed: drop it, keep listening
        key = fields.get("key") == "1"
        if key:
            tiles = list(range(NTILES))
        else:
            tiles = parse_tile_map(fields.get("map"))
            if tiles is None:
                return out
        if total != len(tiles) * TILE_BYTES:
            return out          # header disagrees with itself
        base = None
        try:
            base = int(fields["base"])
        except (KeyError, ValueError):
            pass
        if not key and st.acked_id is not None and base is not None \
                and base != st.acked_id:
            # A delta against a frame we never ACKed (or already
            # forgot): its tiles are differences from a picture we
            # do not hold, so compositing them would smear garbage
            # in. Refuse the frame whole; our repeated ACK tells
            # the sender which base to re-delta against.
            st.mismatch += 1
            return out
        st.pending = _VidPending(frame_id, key, base, tiles, total,
                                 _as_int(fields.get("t")), now)
        return out

    def feed_chunk(self, tag, fields, payload, now):
        st = self.tags.get(tag)
        if st is None or st.pending is None:
            return []
        try:
            frame_id = int(fields["frame"])
            off = int(fields["off"])
        except (KeyError, ValueError):
            return []
        if frame_id != st.pending.frame_id:
            return []
        st.pending.feed(off, payload)
        if st.pending.complete():
            return self._flush(tag, now)
        return []

    def flush_due(self, now):
        out = []
        for tag, st in list(self.tags.items()):
            p = st.pending
            if p is None:
                continue
            if now - p.created >= self.timeout:
                st.pending = None     # abandoned, never shown late
            elif now - p.created >= self.deadline:
                out += self._flush(tag, now)
        return out

    def _flush(self, tag, now):
        st = self.tags[tag]
        p = st.pending
        if p is None:
            return []
        st.pending = None
        if p.key:
            # a keyframe replaces the picture wholesale: composite
            # onto black, never onto the old base -- a partial
            # keyframe shows its holes as black, honestly
            picture = _composite(None, p)
        else:
            if st.base is None:
                return []       # delta with no base held: nothing
                                # honest to show yet
            picture = _composite(st.base, p)
        complete = p.complete()
        fr = VidFrame(tag, p.frame_id, VIDEO_W, VIDEO_H, picture,
                      p.t_console, datetime.datetime.now(), complete)
        if complete:
            st.base = picture
            st.acked_id = p.frame_id
        return [fr]


def _as_int(s):
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------
# Back-channel lines (receiver -> console, protocol section 7.4).
# Plain v1-shaped text lines, sent to the source address of the
# tag's own datagrams. The console treats every one as a hint.
# ------------------------------------------------------------------

def ack_line(tag, frame_id, key=False):
    """'I hold frame <id> as my base' -- sent on every completed
    video frame and re-sent about once a second while live mode
    is on, so a sender that missed one re-syncs its delta base.
    key=True asks for a keyframe next (bootstrap / resync)."""
    line = "%s W2ACK frame=%d" % (tag, frame_id)
    if key:
        line += " key=1"
    return line


def mode_line(tag, mode, rate=None):
    """The per-tag view mode the app is asking for:
    mode=stills|live|off, rate= the live rate in Hz."""
    line = "%s W2MODE mode=%s" % (tag, mode)
    if rate:
        line += " rate=%d" % rate
    return line


# ------------------------------------------------------------------
# Recording: while REC is on, every DISPLAYED video frame lands
# in the session's frames folder as a PNG, indexed by video.jsonl
# -- the "watch the run" replay source. What Nate saw is what he
# gets: partial frames are recorded too, flagged as partial.
# ------------------------------------------------------------------

INDEX_NAME = "video.jsonl"


class VideoRecorder(object):
    def __init__(self, session_frames_dir):
        self.dir = session_frames_dir
        os.makedirs(self.dir, exist_ok=True)
        self.index_path = os.path.join(self.dir, INDEX_NAME)
        self.count = 0

    def write(self, frame):
        png = wframes.png_bytes_from_rgb565(frame.data, frame.w,
                                            frame.h)
        stamp = frame.rx_wall.strftime("%H%M%S") \
            if frame.rx_wall else "000000"
        name = "vid-%06d-%s.png" % (frame.frame_id, stamp)
        path = os.path.join(self.dir, name)
        n = 2
        while os.path.exists(path):
            name = "vid-%06d-%s-%d.png" % (frame.frame_id, stamp, n)
            path = os.path.join(self.dir, name)
            n += 1
        with open(path, "wb") as fh:
            fh.write(png)
        rec = {"frame": frame.frame_id, "file": name,
               "t": frame.t_console,
               "rx": frame.rx_wall.isoformat()
               if frame.rx_wall else None,
               "partial": not frame.complete}
        with open(self.index_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
        self.count += 1
        return path


def load_video_index(session_frames_dir):
    """The recorded-frame index for a session frames folder,
    oldest first; [] when the session has no recording."""
    path = os.path.join(session_frames_dir, INDEX_NAME)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh
                    if line.strip()]
    except (OSError, ValueError):
        return []
    rows = [r for r in rows if isinstance(r, dict)
            and "file" in r]
    rows.sort(key=lambda r: (r.get("rx") or "", r.get("frame") or 0))
    return rows
