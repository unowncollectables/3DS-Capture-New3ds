"""THE WITNESS -- receiver core (protocol parsing, listener, captures).

Grown from witness-receiver2.py's core (Sam B31 programme); the wire
format is programme-support/witness-protocol.md (v1 lines + the v2
screenshot family + the v3 live-view family and auto-discovery
beacon, section 7 -- the video assembler itself lives in wvideo).
No Tkinter anywhere in this module: it imports and runs headless,
which is what the selftest uses.

What v3 adds over the v2 core:
  * packet-gap accounting -- every W31 sample carries the console's
    own net=<sent>/<failed> counters, so the receiver can compute
    exactly how many datagrams never arrived between two samples
    and surface them as ("gap", ...) events instead of letting the
    feed look continuous when it wasn't;
  * the same accounting is exposed as a pure function
    (gap_events_for_samples) so the session library can recompute
    gaps from a stored capture's own counters.
  * W31LIVE heartbeat lines (Sam B33+, designed against
    sam-3ds-port/phase2/flood-pump-research.md section 6): the
    sampler's stamp-free view of the engine -- raw backend counters
    and the load-progress counters, read straight from engine
    memory. They let the state machine tell a load or a stamp-path
    blind spot from a true freeze. The parse is deliberately
    tolerant (alias field names, unknown fields ignored): builds
    without W31LIVE behave exactly as before.
"""

import datetime
import os
import queue
import re
import socket
import threading
import time

import wvideo

DEFAULT_PORT = 39731

DWELL_LOW_MS = 1000       # engdwell below this: the frame loop cycled
                          # within the last second -- alive by definition
PARK_DWELL_MS = 2000      # library episode threshold (wsessions): a
                          # capture's park episodes are runs of samples
                          # at/above this dwell
FREEZE_WINDOW_S = 3.0     # engine counters identical this long, with
                          # packets still arriving: a true freeze
DISCONNECT_AFTER_S = 8.0  # no packet for this long: the stream is gone
BEACON_INTERVAL_S = 2.0   # auto-discovery beacon cadence while
                          # listening (protocol section 7.4)
BEACON_ERROR_REPORT_S = 30.0  # beacon send failures are surfaced
                          # at most this often (first failure at
                          # once, then a count-and-summarise event
                          # per window): a beacon that can never
                          # send must be visible, never spammy --
                          # and never silent again (B34 verdict
                          # section 2.3: the old except-swallow made
                          # a dead beacon unobservable)
LIVE_EVIDENCE_S = 12.0    # heartbeat (W31LIVE) movement counts as
                          # evidence while it is younger than this
                          # AND was bracketed after the stamp path
                          # last progressed -- the same order of
                          # sustained window as the freeze rule, so
                          # sub-states cannot flicker sample to
                          # sample

# The counters that prove the ENGINE is progressing between samples.
# Deliberately NOT seq / t / net: the witness sampler itself advances
# those while it goes on reporting a parked engine (Sam B31: the
# sampler streamed for 48 s over a frozen world, net counter climbing
# the whole time), so they cannot discriminate a live engine from a
# dead one. engframes/draws/staged/gxsub only move when the game does.
PROGRESS_FIELDS = ("engframes", "draws", "staged", "gxsub")

CHUNK_PAYLOAD_MAX = 1372  # bytes of frame payload per chunk datagram
FRAME_TIMEOUT_S = 5.0     # incomplete frames are dropped whole after this
FRAME_MAX_BYTES = 4 * 1024 * 1024   # a frame header claiming more
                          # than this is a lying/malformed packet:
                          # the real full-res frame is 192,000 B,
                          # and the assembler would otherwise
                          # allocate whatever a stranger claims
FRAME_MAX_DIM = 8192      # per-axis sanity cap, same reasoning
FRAME_MAX_CHUNKS = 4096
FRAME_MAX_PENDING = 16    # incomplete frames held at once, across
                          # all tags: each pending frame pre-allocates
                          # its full claimed size (up to
                          # FRAME_MAX_BYTES), so an uncapped pending
                          # table lets a burst of distinct frame ids
                          # -- broken client or a stranger on the
                          # LAN -- pin hundreds of MB inside the
                          # timeout window. Real senders run one
                          # screenshot at a time; 16 is generous.
EVENTS_MAX = 8192         # receiver -> UI event queue bound: the
                          # receiver thread must never grow memory
                          # without limit behind a stalled or dead
                          # UI. Feed "line" events are droppable at
                          # the bound (the capture file on disk is
                          # the complete record; the feed is a view),
                          # control events evict the oldest queued
                          # event instead -- see _emit().
MAX_OPEN_CAPTURES = 8     # capture files kept open at once: one
                          # handle per tag forever would grow with
                          # every distinct (or absurd) tag a long
                          # run ever sees. Evicted files reopen in
                          # append mode on that tag's next line.
FILENAME_PART_MAX = 48    # per-component cap for capture filenames:
                          # the wire tag is unbounded (a build token
                          # can run to the datagram limit), but
                          # filesystem name limits are not -- an
                          # over-long component made open() raise on
                          # EVERY line of that tag, silently
                          # un-filing and un-stating the stream.

TAG_RE = re.compile(r"^([A-Za-z0-9]+)/([A-Za-z0-9.\-]+)\s")
FIELD_RE = re.compile(r"(\w+)=([^\s]+)")
WP_RE = re.compile(r"^([A-Za-z0-9_]+)\((\d+)\)$")

# The user-facing live states (plus IDLE before the first line):
#   WORKING      packets arriving AND the engine is progressing --
#                any progress counter changed since the last sample,
#                or dwell is low. A long LOAD is WORKING: the frame
#                loop is quiet for minutes, but the staged/upload
#                counters climb the whole time.
#   LOADING      the stamp path is frozen, but the W31LIVE
#                heartbeat's load counters are climbing: a load is
#                in progress and narrating itself. A sub-state of
#                WORKING for alert purposes -- it never alerts.
#   STALE        the stamp path is frozen, but the heartbeat's raw
#                engine counters are moving: the engine is alive
#                somewhere the stamps cannot see (Sam B32's false
#                "crash" was this shape). The witness is blind, and
#                the banner says so instead of crying crash.
#   CRASHED      packets still arriving, but every progress counter
#                has been frozen for FREEZE_WINDOW_S and the
#                heartbeat (when the build sends one) is frozen
#                too -- the true park (B31's terminal state:
#                draws/staged/frames flat).
#   DISCONNECTED packets stopped for DISCONNECT_AFTER_S, or the
#                console sent its clean W31END goodbye.
WORKING = "WORKING"
LOADING = "LOADING"
STALE = "STALE"
CRASHED = "CRASHED"
DISCONNECTED = "DISCONNECTED"
IDLE = "IDLE"


def safe(name):
    return re.sub(r"[^A-Za-z0-9.\-]", "_", name)


def parse_record(text):
    """Split a line's record part into (keyword, {key: value})."""
    parts = text.split(None, 1)
    if len(parts) < 2:
        return (parts[0] if parts else ""), {}
    return parts[0], dict(FIELD_RE.findall(parts[1]))


def wp_name(value):
    """'RENDER_START(2)' -> 'RENDER_START'; anything else -> value."""
    if not value:
        return None
    m = WP_RE.match(value)
    return m.group(1) if m else value


def as_int(s):
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


def net_sent(fields):
    """The console's datagrams-sent counter from a line's net= field.

    net=<sent>/<failed>; -1/-1 means the net channel was compiled
    out, in which case gap accounting is impossible (returns None).
    """
    raw = fields.get("net")
    if not raw or "/" not in raw:
        return None
    sent = as_int(raw.split("/", 1)[0])
    if sent is None or sent < 0:
        return None
    return sent


# ------------------------------------------------------------------
# W31LIVE heartbeat parsing.
#
# The wire shape (Sam patch 40 / Build 33, from
# flood-pump-research.md section 6.1): the sampler reads the raw
# backend counters, the load-progress struct (CTR_gLoadCounts)
# and the load-bracket state straight from engine memory -- none
# of it passes through the stamp path -- and emits them, paired
# with every W31 sample, on a W31LIVE line:
#
#   W31LIVE t=<ms> live=<FLOW|LOAD|MOVE|STILL> raweng=<n>
#           rawframes=<n> rawdraws=<n> rawstaged=<n>
#           bracket=<fn|-> loadvalid=<0|1> loaddone=<n>
#           loadtotal=<n> loadkind=<0|1|2> loadpct=<per-mille>
#           loaddesc=<token|->
#
# live= is the console's own discriminator (the same field rides
# the W31 line as a trailing field); the counters ride along so a
# verdict never has to take the label on faith. loadpct is
# PER-MILLE (0..1000). bracket is ground truth, not inference: a
# load bracket (NewGame / LoadGame / JoinGame) is open on the
# engine's stack, or it is "-". loadvalid=0 marks the load
# counters as not currently meaningful. loaddesc is one
# sanitised token ("-" for none).
#
# The parse stays tolerant -- alias spellings for other ports or
# future renames, unknown fields ignored -- because the receiver
# must never be the reason a stream reads wrong.
# ------------------------------------------------------------------

_LIVE_RAW_ALIASES = (
    ("engframes", ("raweng", "rengframes", "rawengframes",
                   "liveengframes", "engframes")),
    ("frames", ("rawframes", "rframes", "frames")),
    ("draws", ("rawdraws", "rdraws", "draws")),
    ("staged", ("rawstaged", "rstaged", "staged")),
)

_LIVE_DESC_RE = re.compile(r"\b(?:loaddesc|lddesc|desc)=(.+)$")
_NO_TOKEN = ("-", "", "none", "null")


def _first_value(fields, names):
    for name in names:
        v = fields.get(name)
        if v is not None and v != "":
            return v
    return None


def _first_int(fields, names):
    v = _first_value(fields, names)
    return as_int(v) if v is not None else None


def parse_live(fields, record=None):
    """Parse one W31LIVE line's fields into the heartbeat view.

    Returns a dict: raw_sig / load_sig (movement signatures, tuples
    of the counters present, or None when the line carries none of
    that family), load_reported / load_active, bracket (the open
    load bracket's name or None), and the load facts (frac, done,
    total, kind, desc) for display. Never raises: a malformed line
    degrades to an empty view, which the state machine treats as
    "no evidence" -- the pre-W31LIVE behaviour.
    """
    raw = []
    for canon, aliases in _LIVE_RAW_ALIASES:
        v = _first_int(fields, aliases)
        if v is not None:
            raw.append((canon, v))
    bracket = _first_value(fields, ("bracket",))
    if bracket in _NO_TOKEN:
        bracket = None
    valid = _first_value(fields, ("loadvalid",))
    counters_ok = valid is None or str(valid) not in ("0", "false")
    done = total = frac = kind = desc = None
    if counters_ok:
        done = _first_int(fields, ("loaddone", "lddone", "done"))
        total = _first_int(fields, ("loadtotal", "ldtotal", "total"))
        pct = _first_value(fields, ("loadpct",))
        if pct is not None:
            try:
                frac = min(1.0, max(0.0, float(pct) / 1000.0))
            except ValueError:
                frac = None
        if frac is None:
            raw_frac = _first_value(fields,
                                    ("loadfrac", "ldfrac", "frac"))
            if raw_frac is not None:
                try:
                    f = float(str(raw_frac).rstrip("%"))
                    if f > 1.0:
                        f = f / 100.0     # a percent, not a fraction
                    frac = min(1.0, max(0.0, f))
                except ValueError:
                    frac = None
        kind = _first_value(fields, ("loadkind", "ldkind", "kind"))
        if record:
            m = _LIVE_DESC_RE.search(record)
            if m:
                desc = m.group(1).strip() or None
        if desc is None:
            desc = _first_value(fields,
                                ("loaddesc", "lddesc", "desc"))
        if desc in _NO_TOKEN:
            desc = None
    label = _first_value(fields, ("live",))
    if label is not None:
        label = str(label).upper()
        if label not in ("FLOW", "LOAD", "MOVE", "STILL"):
            label = None
    flag = _first_value(fields, ("load", "loading", "inload"))
    family_seen = any(k in fields for k in (
        "bracket", "loadvalid", "loaddone", "lddone", "done",
        "loadtotal", "ldtotal", "total", "loadpct", "loadfrac",
        "ldfrac", "frac", "loadkind", "ldkind", "kind",
        "loaddesc", "lddesc", "desc", "load", "loading", "inload"))
    reported = bracket is not None or any(
        x is not None for x in (done, total, frac, kind, desc, flag))
    if bracket is not None:
        active = True       # a load is on the engine's stack: the
                            # console's ground truth, not inference
    elif flag is not None:
        active = str(flag).lower() not in (
            "0", "false", "no", "off", "done", "idle")
    elif done is not None and total is not None and total > 0:
        active = done < total
    elif frac is not None:
        active = frac < 0.999
    elif kind or desc:
        active = True       # a load is being described: it is on
    else:
        active = False
    sig_parts = []
    if done is not None:
        sig_parts.append(("done", done))
    if total is not None:
        sig_parts.append(("total", total))
    if frac is not None:
        sig_parts.append(("frac", round(frac, 4)))
    if bracket is not None or "bracket" in fields:
        sig_parts.append(("bracket", bracket or "-"))
    return {
        "raw_sig": tuple(raw) if raw else None,
        "load_sig": tuple(sig_parts) if sig_parts else None,
        "live_label": label,
        "load_reported": reported,
        "load_family_seen": family_seen,
        "load_active": bool(active and reported),
        "bracket": bracket,
        "frac": frac,
        "done": done,
        "total": total,
        "kind": kind,
        "desc": desc,
    }


def rgb565_to_ppm(data, w, h):
    """Decode little-endian RGB565 frame bytes to a binary PPM (P6).

    Tkinter's PhotoImage reads PPM natively -- how the GUI displays
    frames with no third-party imaging library.
    """
    out = bytearray(w * h * 3)
    j = 0
    for i in range(0, w * h * 2, 2):
        v = data[i] | (data[i + 1] << 8)
        r5 = (v >> 11) & 0x1F
        g6 = (v >> 5) & 0x3F
        b5 = v & 0x1F
        out[j] = (r5 << 3) | (r5 >> 2)
        out[j + 1] = (g6 << 2) | (g6 >> 4)
        out[j + 2] = (b5 << 3) | (b5 >> 2)
        j += 3
    return b"P6\n%d %d\n255\n" % (w, h) + bytes(out)


# ------------------------------------------------------------------
# Screenshot reassembly (protocol v2) -- unchanged policy from v2:
# a frame with missing chunks is dropped whole, never half-shown.
# ------------------------------------------------------------------

class Frame(object):
    def __init__(self, tag, frame_id, w, h, fmt, data, t_console, rx_wall):
        self.tag = tag
        self.frame_id = frame_id
        self.w = w
        self.h = h
        self.fmt = fmt
        self.data = data
        self.t_console = t_console
        self.rx_wall = rx_wall

    def __repr__(self):
        return "<Frame %s #%s %dx%d %s %dB>" % (
            self.tag, self.frame_id, self.w, self.h, self.fmt,
            len(self.data))


class _Pending(object):
    def __init__(self, w, h, fmt, total, chunks, t_console, now):
        self.w = w
        self.h = h
        self.fmt = fmt
        self.total = total
        self.chunks = chunks
        self.t_console = t_console
        self.created = now
        self.buf = bytearray(total)
        self.got = set()


class FrameAssembler(object):
    def __init__(self, timeout=FRAME_TIMEOUT_S):
        self.timeout = timeout
        self.pending = {}   # (tag, frame_id) -> _Pending
        self.dropped = 0
        # Chunk-level receipts (FRAME-DIAGNOSIS.md): until these
        # existed the receiver counted only completed/dropped
        # FRAMES, so a run where 50,925 chunks were sent and zero
        # frames assembled was indistinguishable from a run where
        # no chunk ever arrived. Every chunk datagram is now
        # accounted: accepted / duplicate / orphan (no live header
        # for its frame) / malformed, and every expired frame
        # leaves a last_drop record (got vs expected + a sample of
        # the missing indices) so one glance at the UI separates
        # "the wire ate them" from "the format is wrong".
        self.chunks_seen = 0
        self.chunks_dup = 0
        self.chunks_orphan = 0
        self.chunks_bad = 0
        self.headers_seen = 0
        self.last_chunk_status = None   # set by every feed_chunk
        self.last_completed = None      # (tag, frame_id, chunks)
        self.last_drop = None           # set by expire()

    def feed_header(self, tag, fields, now):
        try:
            frame_id = int(fields["frame"])
            w = int(fields["w"])
            h = int(fields["h"])
            total = int(fields["bytes"])
            chunks = int(fields["chunks"])
        except (KeyError, ValueError):
            return False
        if not (0 < w <= FRAME_MAX_DIM and 0 < h <= FRAME_MAX_DIM
                and 0 < total <= FRAME_MAX_BYTES
                and 0 < chunks <= FRAME_MAX_CHUNKS):
            return False        # malformed header: drop it, keep listening
        if (tag, frame_id) not in self.pending \
                and len(self.pending) >= FRAME_MAX_PENDING:
            return False    # pending table full (see FRAME_MAX_PENDING):
                            # refuse the new allocation, keep the
                            # frames already in flight
        fmt = fields.get("fmt", "RGB565")
        t_console = as_int(fields.get("t"))
        self.pending[(tag, frame_id)] = _Pending(
            w, h, fmt, total, chunks, t_console, now)
        self.headers_seen += 1
        return True

    def feed_chunk(self, tag, fields, payload, now):
        self.chunks_seen += 1
        try:
            frame_id = int(fields["frame"])
            idx = int(fields["idx"])
            off = int(fields["off"])
        except (KeyError, ValueError):
            self.chunks_bad += 1
            self.last_chunk_status = "bad"
            return None
        p = self.pending.get((tag, frame_id))
        if p is None:
            # No live header for this frame: the header datagram
            # was lost, the frame already expired, or the chunk
            # outran its header. Counted, never silent.
            self.chunks_orphan += 1
            self.last_chunk_status = "orphan"
            return None
        if idx in p.got:
            self.chunks_dup += 1
            self.last_chunk_status = "dup"
            return None
        if off >= p.total:
            self.chunks_bad += 1
            self.last_chunk_status = "bad"
            return None
        self.last_chunk_status = "accepted"
        end = min(off + len(payload), p.total)
        p.buf[off:end] = payload[:end - off]
        p.got.add(idx)
        if len(p.got) < p.chunks:
            return None
        del self.pending[(tag, frame_id)]
        self.last_completed = (tag, frame_id, p.chunks)
        return Frame(tag, frame_id, p.w, p.h, p.fmt, bytes(p.buf),
                     p.t_console, datetime.datetime.now())

    def expire(self, now):
        dead = [k for k, p in self.pending.items()
                if now - p.created > self.timeout]
        for k in dead:
            p = self.pending.pop(k)
            self.dropped += 1
            missing = [i for i in range(p.chunks) if i not in p.got]
            self.last_drop = {
                "tag": k[0], "frame_id": k[1],
                "got": len(p.got), "expected": p.chunks,
                "missing": missing[:8], "n_missing": len(missing),
                "w": p.w, "h": p.h,
            }
        return dead


# ------------------------------------------------------------------
# Per-tag live state, with gap accounting.
# ------------------------------------------------------------------

class TagState(object):
    def __init__(self, tag, game, build):
        self.tag = tag
        self.game = game
        self.build = build
        self.lines = 0
        self.last_rx = None
        self.last_keyword = None
        self.base_state = IDLE
        self.crash_waypoint = None       # engwp of the live crash
        self.ever_crashed = False        # this session saw a crash
        self.last_crash_waypoint = None  # most recent crash's engwp
        self.last_live_state = None      # WORKING/CRASHED, for the
                                         # DISCONNECTED "last seen" note
        self.fields = {}
        self.frames_received = 0
        self.frames_dropped = 0
        self.latest_frame = None
        # live view (protocol v3, wvideo): the back-channel needs
        # somewhere to answer to, and the video counters are the
        # pane's health read
        self.last_addr = None        # (ip, port) of the newest
                                     # datagram from this tag
        self.vid_mode = "stills"     # what the app last asked for
        self.vid_shown = 0           # video frames displayed
        self.vid_complete = 0        # ... of them complete
        self.vid_partial = 0         # ... of them partial
        self.vid_latest = None       # newest displayed VidFrame
        self._ack_due = 0.0          # next periodic W2ACK resend
        # chunk-level frame receipts (see FrameAssembler): enough
        # to say, live, whether chunks are arriving at all and how
        # close the last dead frame came.
        self.frames_seen = 0         # W2SHOT headers received
        self.chunks_seen = 0         # W2CHUNK datagrams received
        self.chunks_orphan = 0       # chunks with no live header
        self.chunks_got_total = 0    # chunks landed, over frames
                                     # that completed or expired
        self.chunks_expected_total = 0
        self.last_frame_fail = None  # plain-language last expiry
        # progress / freeze tracking
        self._sig = None              # last sample's progress signature
        self._last_progress_rx = None  # when counters last moved (or
                                       # dwell was last low)
        self._ended = False           # W31END goodbye received
        # gap accounting
        self.lost_packets = 0        # datagrams known lost, total
        self.gap_events = 0          # number of distinct gaps seen
        self._net_sent_last = None   # console sent-counter at last sample
        self._lines_since_sample = 0  # lines received since that sample
        # heartbeat (W31LIVE) tracking: the sampler's stamp-free
        # view of the engine. Movement is only evidence when it is
        # BRACKETED after the stamp path last progressed -- a
        # change observed at _<fam>_chg_rx whose predecessor line
        # arrived at _<fam>_chg_prev_rx, both at/after
        # _last_progress_rx. A change that merely straddles the
        # freeze start may predate it (the last pre-freeze sample
        # always shows movement), so it proves nothing.
        self.live_fields = {}        # fields of the latest W31LIVE
        self.live_last_rx = None     # when the latest W31LIVE arrived
        self._live_seen = False      # any W31LIVE this session
        self._live_raw_sig = None    # latest raw-counter signature
        self._live_load_sig = None   # latest load-counter signature
        self._live_prev_rx = None    # rx of the previous W31LIVE
        self._raw_chg_rx = None      # rx of the W31LIVE that showed
                                     # a raw-counter change
        self._raw_chg_prev_rx = None  # rx of the W31LIVE before it
        self._load_chg_rx = None     # same pair, for load counters
        self._load_chg_prev_rx = None
        self._load_info = None       # latest parse_live() result

    @staticmethod
    def _signature(fields):
        """The progress counters of one sample as a tuple, or None
        if any of them is missing/unparseable."""
        vals = []
        for key in PROGRESS_FIELDS:
            v = as_int(fields.get(key))
            if v is None:
                return None
            vals.append(v)
        return tuple(vals)

    # -- heartbeat (W31LIVE) ---------------------------------------

    def _family_fresh(self, chg_rx, chg_prev_rx, now):
        """Heartbeat movement as freeze evidence: a counter change
        bracketed entirely after the stamp path last progressed,
        and still young. The bracketing is what separates "the
        engine moved during this freeze" from "the engine moved
        just before it" -- the last pre-freeze line always shows
        movement, so an unbracketed change proves nothing."""
        if chg_rx is None or chg_prev_rx is None:
            return False
        if self._last_progress_rx is not None \
                and chg_prev_rx < self._last_progress_rx:
            return False
        return now - chg_rx <= LIVE_EVIDENCE_S

    def _load_active_now(self):
        return bool(self._load_info and self._load_info["load_active"])

    def _bracket_open_now(self):
        """A load bracket is open on the engine's stack, per the
        latest heartbeat line: the console's ground truth that a
        synchronous load is in progress, independent of whether
        its counters happen to be ticking this second (Sam's
        pass-2 read ticks nothing for minutes at a time)."""
        return bool(self._load_info and self._load_info.get("bracket"))

    def _freeze_verdict(self, now):
        """The stamp path is frozen past the window; the heartbeat
        decides what that means. A load bracket open, or load
        counters climbing under an active load: LOADING. Raw
        counters moving any other way: STALE (the engine lives
        where the stamps cannot see). Neither: CRASHED. With no
        W31LIVE at all (every build before B33) there is no
        evidence and the verdict is CRASHED, exactly as the
        machine has always read it."""
        if self._bracket_open_now():
            return LOADING
        if self._load_active_now() and self._family_fresh(
                self._load_chg_rx, self._load_chg_prev_rx, now):
            return LOADING
        if self._family_fresh(
                self._raw_chg_rx, self._raw_chg_prev_rx, now):
            return STALE
        return CRASHED

    def _apply_verdict(self, verdict):
        """Set base_state from a freeze verdict, keeping the crash
        bookkeeping (waypoint, session history) truthful."""
        if verdict == CRASHED and self.base_state != CRASHED:
            self.crash_waypoint = wp_name(self.fields.get("engwp"))
            self.ever_crashed = True
            self.last_crash_waypoint = self.crash_waypoint
        if verdict != CRASHED:
            self.crash_waypoint = None
        self.base_state = verdict
        self.last_live_state = verdict

    def _reevaluate_freeze(self, now):
        """Re-run the freeze verdict when a W31LIVE line lands.
        Fresh heartbeat evidence can soften a standing CRASHED to
        LOADING/STALE the moment it arrives; and if the samples
        stopped but the heartbeat still talks, its silence can
        harden a quiet WORKING into the verdict the evidence
        supports instead of leaving a stale WORKING on the wall."""
        if self._ended or self._last_progress_rx is None:
            return
        if now - self._last_progress_rx < FREEZE_WINDOW_S:
            return
        self._apply_verdict(self._freeze_verdict(now))

    def _note_live(self, fields, now, record=None):
        """Track one W31LIVE heartbeat line."""
        info = parse_live(fields, record)
        self.live_fields = fields
        self.live_last_rx = now
        self._live_seen = True
        prev_rx = self._live_prev_rx
        if info["raw_sig"] is not None:
            if self._live_raw_sig is not None \
                    and info["raw_sig"] != self._live_raw_sig:
                self._raw_chg_rx = now
                self._raw_chg_prev_rx = prev_rx
            self._live_raw_sig = info["raw_sig"]
        if info["load_family_seen"]:
            # the latest line that speaks for the load family is
            # the freshest truth about it -- including when what
            # it says is "no load" (a stale active load must not
            # outlive the lines that replaced it)
            self._load_info = info
            if info["load_sig"] is not None:
                if self._live_load_sig is not None \
                        and info["load_sig"] != self._live_load_sig:
                    self._load_chg_rx = now
                    self._load_chg_prev_rx = prev_rx
                self._live_load_sig = info["load_sig"]
        # the line's own live= label corroborates the counters
        self._note_disc(fields, now)
        self._live_prev_rx = now
        self._reevaluate_freeze(now)

    def _note_disc(self, fields, now):
        """The in-band discriminator section 6 also puts on the
        W31 line itself: the console asserting, in band, that its
        raw counters are moving (or that a load is running) while
        the cell is frozen. Trusted as heartbeat evidence with the
        sample itself as the bracket's near edge; unrecognised
        values are ignored, so a different wording costs nothing."""
        disc = ""
        for key in ("disc", "live", "rawstate"):
            if fields.get(key):
                disc = str(fields[key]).upper()
                break
        # B33's vocabulary: FLOW (stamps fresh -- the stamp path
        # speaks for itself, no evidence needed), LOAD, MOVE,
        # STILL (the console agreeing nothing moved -- also no
        # evidence; it is the absence of a claim, not a claim).
        if disc in ("LOADING", "LOAD"):
            self._load_chg_rx = now
            self._load_chg_prev_rx = self._last_progress_rx
            if not self._load_info:
                self._load_info = {
                    "raw_sig": None, "load_sig": None,
                    "load_reported": True, "load_family_seen": True,
                    "load_active": True, "bracket": None,
                    "frac": None, "done": None, "total": None,
                    "kind": None, "desc": None,
                }
            else:
                self._load_info["load_active"] = True
        elif disc in ("MOVE", "MOVING", "ALIVE", "STALE",
                      "RAW_MOVING"):
            self._raw_chg_rx = now
            self._raw_chg_prev_rx = self._last_progress_rx

    def load_note(self):
        """'loading — <phase>' for the banner detail line: the
        console's own description of the load when it gave one,
        else its kind, with the progress figure when known."""
        info = self._load_info or {}
        what = info.get("desc") or info.get("kind")
        if what is not None and str(what).isdigit():
            what = None     # B33's kind is a numeric code, not a
                            # phrase -- never banner it raw
        if not what:
            what = "working"
        what = str(what).replace("_", " ")
        pct = None
        if info.get("frac") is not None:
            pct = int(round(info["frac"] * 100))
        elif info.get("done") is not None \
                and info.get("total"):
            pct = int(round(100.0 * info["done"] / info["total"]))
        if pct is not None:
            return "loading — %s (%d%%)" % (what, pct)
        return "loading — %s" % what

    @staticmethod
    def stale_note():
        """The banner's honest wording for STALE."""
        return ("I can't see the engine — the heartbeat says it is "
                "alive, but the stamps have gone blind; the game "
                "may be fine")

    def note_line(self, keyword, fields, now, record=None):
        """Track one received text line. Returns a gap size (>0) if
        this line proves datagrams were lost before it, else 0."""
        self.lines += 1
        self.last_rx = now
        self.last_keyword = keyword
        gap = 0
        if keyword == "W31":
            sent = net_sent(fields)
            if sent is not None and self._net_sent_last is not None:
                expected = sent - self._net_sent_last
                received = self._lines_since_sample + 1
                gap = max(0, expected - received)
                if gap > 0:
                    self.lost_packets += gap
                    self.gap_events += 1
            if sent is not None:
                self._net_sent_last = sent
            self._lines_since_sample = 0
            self.fields = fields
            self._ended = False
            # Progress is counter MOVEMENT, not dwell: during a load
            # the frame loop sits at one waypoint for minutes (dwell
            # huge) while staged/gxsub climb -- that is a working
            # game. A crash is the opposite shape: the sampler keeps
            # reporting, but nothing in the snapshot moves at all.
            engdwell = as_int(fields.get("engdwell"))
            dwell_low = (engdwell is not None
                         and engdwell < DWELL_LOW_MS)
            sig = self._signature(fields)
            progressed = dwell_low or (
                sig is not None and self._sig is not None
                and sig != self._sig)
            if sig is not None:
                self._sig = sig
            if progressed or self._last_progress_rx is None:
                self._last_progress_rx = now
            self._note_disc(fields, now)
            if progressed:
                self.base_state = WORKING
                self.crash_waypoint = None
                self.last_live_state = WORKING
            elif self._bracket_open_now() or (
                    self._load_active_now() and self._family_fresh(
                        self._load_chg_rx, self._load_chg_prev_rx,
                        now)):
                # Positive evidence needs no waiting window: the
                # heartbeat is watching a load climb right now, or
                # a load bracket stands open on the engine's
                # stack. (Silence-based verdicts below still wait
                # the full freeze window -- no flicker.)
                self.base_state = LOADING
                self.crash_waypoint = None
                self.last_live_state = LOADING
            elif now - self._last_progress_rx >= FREEZE_WINDOW_S:
                self._apply_verdict(self._freeze_verdict(now))
            else:
                self.base_state = WORKING
                self.crash_waypoint = None
                self.last_live_state = WORKING
        else:
            self._lines_since_sample += 1
            if keyword == "W31HEAD":
                # a fresh stream: new session, stand down at once
                self.base_state = WORKING
                self.crash_waypoint = None
                self.ever_crashed = False
                self.last_crash_waypoint = None
                self.last_live_state = WORKING
                self._sig = None
                self._last_progress_rx = now
                self._ended = False
                # a new session's heartbeat starts from a blank
                # slate too: last session's evidence must not
                # soften this session's first freeze
                self.live_fields = {}
                self.live_last_rx = None
                self._live_seen = False
                self._live_raw_sig = None
                self._live_load_sig = None
                self._live_prev_rx = None
                self._raw_chg_rx = None
                self._raw_chg_prev_rx = None
                self._load_chg_rx = None
                self._load_chg_prev_rx = None
                self._load_info = None
                # a new console session resets the sent counter
                self._net_sent_last = None
                self._lines_since_sample = 0
            elif keyword == "W31END":
                self._ended = True
            elif keyword == "W31LIVE":
                self._note_live(fields, now, record)
            # W31RING deliberately has no state effect: the ring dump
            # fires on dwell alone, which loads also produce -- the
            # samples' counters are the only crash evidence.
        return gap

    def display_state(self, now):
        if self._ended:
            return DISCONNECTED
        if (self.last_rx is not None
                and now - self.last_rx > DISCONNECT_AFTER_S
                and self.base_state in (WORKING, LOADING, STALE,
                                        CRASHED)):
            return DISCONNECTED
        return self.base_state

    def disconnect_note(self):
        """The 'last seen ...' half of the DISCONNECTED banner."""
        if self.last_live_state == CRASHED:
            if self.last_crash_waypoint:
                return "last seen CRASHED @ %s" % self.last_crash_waypoint
            return "last seen CRASHED"
        if self.last_live_state == LOADING:
            return "last seen LOADING"
        if self.last_live_state == STALE:
            return "last seen WITNESS STALE"
        return "last seen WORKING"

    def last_packet_age(self, now):
        if self.last_rx is None:
            return None
        return max(0.0, now - self.last_rx)


def gap_events_for_samples(samples):
    """Recompute datagram gaps from a stored capture's W31 samples.

    samples: ordered list of dicts with at least 'net_sent' (or None)
    and 'lines_before' (text lines in the file between the previous
    sample and this one, not counting this sample). Returns a list
    of (sample_index, lost_count) with lost_count > 0. Mirrors
    TagState's live math exactly, so live and library agree.
    """
    out = []
    last = None
    for i, s in enumerate(samples):
        sent = s.get("net_sent")
        if sent is not None and last is not None:
            expected = sent - last
            received = s.get("lines_before", 0) + 1
            lost = expected - received
            if lost > 0:
                out.append((i, lost))
        if sent is not None:
            last = sent
    return out


# ------------------------------------------------------------------
# The listener core. Events on .events:
#   ("tag", tag)             first sight of a tag
#   ("line", tag, text)      a text line, received + filed
#   ("gap", tag, lost)       this line proved `lost` datagrams missing
#   ("frame", tag, Frame)    a screenshot frame completed
#   ("crashed", tag, wp)     tag transitioned into CRASHED
#   ("beacon_error", msg, n) the discovery beacon failed to send
#                            (rate-limited; n = failures so far in
#                            this streak, msg summarises any the
#                            rate limit suppressed)
#   ("beacon_recovered", n)  the beacon sends again after a streak
#                            of n failures
# ------------------------------------------------------------------

class WitnessCore(object):
    def __init__(self, outdir, bind="", port=DEFAULT_PORT,
                 frame_timeout=FRAME_TIMEOUT_S):
        self.outdir = outdir
        self.bind = bind
        self.port = port
        # One lock for every piece of receiver state (tags, the
        # assemblers, the open capture files, the beacon counters):
        # tick() runs on BOTH the receiver thread (socket timeout)
        # and the UI thread (the poll calls it), and handle_datagram
        # races both -- e.g. expire() popping a pending frame while
        # feed_chunk completes it raised KeyError on whichever thread
        # lost. All public entry points take this (re-entrant) lock;
        # the UI's direct reads of TagState fields stay lock-free on
        # purpose: they are single int/str/None reads, atomic under
        # the GIL, and a repaint must never block the receiver.
        self._lock = threading.RLock()
        self.events = queue.Queue(maxsize=EVENTS_MAX)
        self.events_dropped = 0   # events shed at the queue bound
        self.tags = {}
        self.assembler = FrameAssembler(timeout=frame_timeout)
        self.vasm = wvideo.VideoAssembler()
        self._send_sock = None       # back-channel socket (lazy)
        self._beacon_due = 0.0       # next discovery beacon
        self.beacon_dest = None      # None = broadcast on the
                                     # witness port; tests override
        # beacon failure surfacing (see send_beacon): the running
        # total, the current streak, and the latest error in plain
        # language for any surface that wants to read them direct
        self.beacon_failures = 0     # failed sends, total
        self.beacon_last_error = None  # str of the latest OSError
        self._beacon_streak = 0      # failures since last success
        self._beacon_suppressed = 0  # failures the rate limit held
        self._beacon_reported_at = None  # monotonic of last event
        self.stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        self._files = {}
        self.rcvbuf = None        # granted SO_RCVBUF, set by start()
        self._sock = None
        self._thread = None
        self._running = False
        os.makedirs(outdir, exist_ok=True)

    def start(self):
        if self._running:
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except OSError:
            pass
        # FRAME-DIAGNOSIS.md: a v2 frame is a 35-140 datagram burst
        # (~50-200 KB) arriving faster than any drain loop can run.
        # The OS-default receive buffer (64 KiB on Windows) holds
        # only the head of such a burst; the rest is dropped by the
        # OS before Python ever sees it -- silently, which is how
        # B32 could end with 374/374 headers received and zero
        # frames assembled. Ask for 4 MiB; the OS clamps to its
        # own maximum, and whatever it grants is on .rcvbuf.
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF,
                            4 * 1024 * 1024)
        except OSError:
            pass
        try:
            self.rcvbuf = sock.getsockopt(socket.SOL_SOCKET,
                                          socket.SO_RCVBUF)
        except OSError:
            self.rcvbuf = None
        sock.bind((self.bind, self.port))
        sock.settimeout(0.25)
        self._sock = sock
        self.port = sock.getsockname()[1]
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    def close(self):
        self.stop()
        with self._lock:
            for fobj, _ in self._files.values():
                try:
                    fobj.close()
                except Exception:
                    pass
            self._files.clear()

    @property
    def running(self):
        return self._running

    def _loop(self):
        while self._running:
            try:
                # 65535 is the largest buffer a UDP datagram can
                # ever need (the protocol maximum is 65507), so a
                # single packet's memory is hard-bounded here by
                # the protocol itself -- no separate size check
                # can be bypassed or needs tuning.
                data, addr = self._sock.recvfrom(65535)
            except socket.timeout:
                self.tick(time.monotonic())
                continue
            except OSError:
                break
            try:
                self.handle_datagram(data, time.monotonic(), addr)
            except Exception:
                # One poisonous datagram must never kill the
                # listener: the stream it would silence is the
                # evidence for whatever happens next.
                continue

    def tick(self, now):
        with self._lock:
            self._tick(now)

    def _tick(self, now):
        for tag, _fid in self.assembler.expire(now):
            st = self.tags.get(tag)
            if st is not None:
                st.frames_dropped += 1
                d = self.assembler.last_drop
                if d is not None and d["tag"] == tag:
                    st.chunks_got_total += d["got"]
                    st.chunks_expected_total += d["expected"]
                    st.last_frame_fail = (
                        "frame %d died: %d of %d chunks arrived "
                        "(%d never reached this PC)"
                        % (d["frame_id"], d["got"], d["expected"],
                           d["n_missing"]))
        for fr in self.vasm.flush_due(now):
            self._emit_video(fr.tag, fr)
        # auto-discovery beacon (protocol section 7.4): while
        # listening, announce "the witness is here" about every
        # two seconds. A console client adopts the beacon's
        # SOURCE address as its unicast target -- no config file
        # in the normal path, ever (Nate's UX rule #1).
        if self._running and now >= self._beacon_due:
            self._beacon_due = now + BEACON_INTERVAL_S
            self.send_beacon(now=now)
        # while a tag is in live mode, re-send our ACK about once
        # a second: a sender that missed the original re-syncs
        # its delta base against the id we actually hold
        for tag, st in self.tags.items():
            if st.vid_mode == "live" and st.last_addr is not None \
                    and now >= st._ack_due:
                st._ack_due = now + 1.0
                acked = self.vasm.acked_id(tag)
                self.send_back(st.last_addr, wvideo.ack_line(
                    tag, acked if acked is not None else 0,
                    key=acked is None))

    def send_beacon(self, now=None):
        with self._lock:
            return self._send_beacon(now)

    def _send_beacon(self, now=None):
        """One auto-discovery beacon from the listener socket.
        Destination is broadcast on the witness port unless a
        test (or an exotic setup) overrode .beacon_dest.

        A failed send is SURFACED, never swallowed (B34 verdict
        section 2.3): it is counted on .beacon_failures, kept in
        plain language on .beacon_last_error, and reported on the
        events queue as ("beacon_error", msg, streak) -- the
        first failure at once, then at most once per
        BEACON_ERROR_REPORT_S with the suppressed count folded
        into the message. A success after a reported streak
        reports ("beacon_recovered", streak) so the surface can
        stand down. Still returns True/False exactly as before,
        and nothing here raises on an OSError: send_beacon is
        called from tick(), which runs both on the listener
        thread and on the UI poll -- an exception escaping it
        would take either loop down with it."""
        if self._sock is None:
            return False
        dest = self.beacon_dest or ("255.255.255.255", self.port)
        try:
            self._sock.sendto(
                ("W2BEACON v=3 port=%d" % self.port).encode("utf-8"),
                dest)
        except OSError as exc:
            if now is None:
                now = time.monotonic()
            self.beacon_failures += 1
            self._beacon_streak += 1
            self.beacon_last_error = str(exc) or repr(exc)
            if self._beacon_reported_at is None \
                    or now - self._beacon_reported_at \
                    >= BEACON_ERROR_REPORT_S:
                msg = ("beacon send failed: %s (failure %d of "
                       "this streak" % (self.beacon_last_error,
                                        self._beacon_streak))
                if self._beacon_suppressed:
                    msg += (", %d further failure(s) since the "
                            "last report" % self._beacon_suppressed)
                msg += (") -- consoles cannot auto-discover "
                        "this PC")
                self._beacon_suppressed = 0
                self._beacon_reported_at = now
                self._emit(("beacon_error", msg,
                            self._beacon_streak))
            else:
                self._beacon_suppressed += 1
            return False
        if self._beacon_streak:
            streak = self._beacon_streak
            reported = self._beacon_reported_at is not None
            self._beacon_streak = 0
            self._beacon_suppressed = 0
            self._beacon_reported_at = None
            if reported:
                self._emit(("beacon_recovered", streak))
        return True

    def _emit(self, ev, droppable=False):
        """Put one event on the bounded UI queue. At the bound a
        droppable event (a feed line: the capture file already holds
        it) is shed, and a control event evicts the oldest queued
        event -- in practice a stale feed line -- rather than stall
        the receiver thread behind a dead UI. Shedding is counted on
        .events_dropped, never silent."""
        try:
            self.events.put_nowait(ev)
            return
        except queue.Full:
            pass
        self.events_dropped += 1
        if droppable:
            return
        try:
            self.events.get_nowait()
        except queue.Empty:
            pass
        try:
            self.events.put_nowait(ev)
        except queue.Full:
            pass

    def handle_datagram(self, data, now, addr=None):
        with self._lock:
            self._handle_datagram(data, now, addr)

    def _handle_datagram(self, data, now, addr=None):
        nl = data.find(b"\n")
        if nl >= 0:
            head, payload = data[:nl], data[nl + 1:]
        else:
            head, payload = data, b""
        text = head.decode("utf-8", errors="replace").rstrip("\r\n")
        if text.startswith("W2BEACON"):
            return          # our own discovery beacon (or another
                            # app's): never filed, never a tag
        m = TAG_RE.match(text)
        if m:
            game, build = m.group(1), m.group(2)
            tag = "%s/%s" % (game, build)
            record = text[m.end():]
        else:
            game, build, tag, record = None, None, "UNTAGGED", text
        keyword, fields = parse_record(record)

        if keyword == "W2VCHUNK":
            st = self._tag(tag, game, build)
            if addr is not None:
                st.last_addr = addr
            st.last_rx = now
            for fr in self.vasm.feed_chunk(tag, fields, payload, now):
                self._emit_video(tag, fr)
            return

        if keyword == "W2CHUNK":
            st = self._tag(tag, game, build)
            if addr is not None:
                st.last_addr = addr
            frame = self.assembler.feed_chunk(tag, fields, payload, now)
            st.chunks_seen += 1
            if self.assembler.last_chunk_status == "orphan":
                st.chunks_orphan += 1
            st.last_rx = now
            if frame is not None:
                st.frames_received += 1
                done = self.assembler.last_completed
                if done is not None and done[0] == tag:
                    st.chunks_got_total += done[2]
                    st.chunks_expected_total += done[2]
                st.latest_frame = frame
                self._emit(("frame", tag, frame))
            return

        st = self._tag(tag, game, build)
        if addr is not None:
            st.last_addr = addr
        self._file_line(tag, game, build, text)
        if keyword == "W2SHOT":
            if self.assembler.feed_header(tag, fields, now):
                st.frames_seen += 1
        elif keyword == "W2VID":
            for fr in self.vasm.feed_header(tag, fields, now):
                self._emit_video(tag, fr)
        was = st.base_state
        gap = st.note_line(keyword, fields, now, record=record)
        self._emit(("line", tag, text), droppable=True)
        if gap > 0:
            self._emit(("gap", tag, gap))
        if st.base_state == CRASHED and was != CRASHED:
            self._emit(("crashed", tag, st.crash_waypoint))

    # -- live view (protocol v3): display + the back-channel ---------

    def _emit_video(self, tag, fr):
        st = self.tags.get(tag)
        if st is None:
            return
        st.vid_shown += 1
        if fr.complete:
            st.vid_complete += 1
        else:
            st.vid_partial += 1
        st.vid_latest = fr
        self._emit(("video", tag, fr), droppable=True)
        if fr.complete and st.last_addr is not None:
            # the ACK is delta-base sync, not a repair request:
            # the sender never resends anything -- it computes
            # the NEXT frame's delta against the frame this ACK
            # names (protocol section 7.3)
            self.send_back(st.last_addr,
                           wvideo.ack_line(tag, fr.frame_id))

    def send_back(self, addr, text):
        with self._lock:
            return self._send_back(addr, text)

    def _send_back(self, addr, text):
        """One back-channel datagram to a console. Fire-and-
        forget exactly like the forward path: a failed send is
        retried never -- the periodic ACK resend and the beacon
        cadence are the recovery, by design."""
        if addr is None:
            return False
        try:
            sock = self._sock
            if sock is None:
                if self._send_sock is None:
                    self._send_sock = socket.socket(
                        socket.AF_INET, socket.SOCK_DGRAM)
                sock = self._send_sock
            sock.sendto(text.encode("utf-8"), addr)
            return True
        except OSError:
            return False

    def set_video_mode(self, tag, mode, rate=None):
        with self._lock:
            return self._set_video_mode(tag, mode, rate)

    def _set_video_mode(self, tag, mode, rate=None):
        """Ask a console for a per-tag view mode (W2MODE), and
        bootstrap live mode: entering it with no base held asks
        for a keyframe. The console treats both lines as hints;
        its own gates and the beacon state decide what it
        actually sends."""
        st = self.tags.get(tag)
        if st is None:
            return False
        st.vid_mode = mode
        ok = False
        if st.last_addr is not None:
            ok = self.send_back(st.last_addr,
                                wvideo.mode_line(tag, mode, rate))
            if mode == "live" and not self.vasm.has_base(tag):
                self.send_back(st.last_addr, wvideo.ack_line(
                    tag, 0, key=True))
        return ok

    def _tag(self, tag, game, build):
        st = self.tags.get(tag)
        if st is None:
            st = TagState(tag, game or "UNTAGGED", build or "")
            self.tags[tag] = st
            self._emit(("tag", tag))
        return st

    def _file_line(self, tag, game, build, text):
        entry = self._files.get(tag)
        if entry is None:
            if len(self._files) >= MAX_OPEN_CAPTURES:
                # evict the longest-open capture (dicts keep
                # insertion order); it reopens in append mode on
                # its tag's next line, so nothing is lost -- see
                # MAX_OPEN_CAPTURES for why the table is capped
                oldest = next(iter(self._files))
                try:
                    self._files.pop(oldest)[0].close()
                except Exception:
                    pass
            if game is not None:
                # components capped for the filesystem, NOT for
                # the tag's identity: two tags differing only past
                # the cap would share a file, which beats the old
                # behaviour -- open() raising on every line and
                # the stream going entirely unfiled (see
                # FILENAME_PART_MAX)
                name = "witness-%s-%s-%s.log" % (
                    safe(game)[:FILENAME_PART_MAX],
                    safe(build)[:FILENAME_PART_MAX], self.stamp)
            else:
                name = "witness-untagged-%s.log" % self.stamp
            path = os.path.join(self.outdir, name)
            entry = (open(path, "a", encoding="utf-8"), path)
            self._files[tag] = entry
        entry[0].write(text + "\n")
        # flush per line, deliberately, and never fsync: the live
        # digest/summary path re-parses this file from a separate
        # open while the stream is still running, so a line must be
        # visible to other readers the moment it lands. flush() is
        # a userspace->OS hand-off (cheap, no disk seek); the fsync
        # storm this comment exists to forbid would be one physical
        # commit per line.
        entry[0].flush()

    def capture_path(self, tag):
        entry = self._files.get(tag)
        return entry[1] if entry else None
