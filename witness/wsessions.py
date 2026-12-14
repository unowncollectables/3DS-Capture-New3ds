"""THE WITNESS -- session library: index and reopen capture files.

A *session* is one per-tag capture file, written by any receiver
version (v1, v2, v3 -- the filename pattern is a standing contract
and does not change):

    witness-<GAME>-<BUILD>-<YYYYMMDD-HHMMSS>.log

This module parses captures into Session objects: identity (game,
build, date), duration, line count, outcome (CLEAN / PARKED /
INCOMPLETE), the W31 sample series for the timeline, park episodes
with their transition-ring lines attached, and datagram gaps
recomputed from the console's own net= counters (the same math the
live core uses -- see wcore.gap_events_for_samples).

Captures from W31LIVE builds (Sam B33+) also carry the sampler's
heartbeat lines. A dwell episode the heartbeat explains -- load
counters climbing through it, or raw engine counters moving while
the stamps were blind -- is not a park: it is filed as a load
episode (its time counted as load time) or a witness-stale span
instead, and only unexplained episodes keep the PARKED outcome.
Captures without W31LIVE parse exactly as they always have.

The index is cached in witness-index.json inside the captures
folder, keyed by filename + mtime + size, so reopening the library
doesn't re-parse megabytes of logs -- and a capture whose file
changed is always re-parsed.
"""

import json
import os
import re

import wcore

CAPTURE_RE = re.compile(r"^witness-(.+)-(\d{8})-(\d{6})\.log$")
INDEX_NAME = "witness-index.json"

RING_LINES_KEPT = 4096    # ring lines STORED per episode (and in
                          # the pre-episode pending list): the digest
                          # prints the first 40 and the timeline shows
                          # them, but a capture whose console dumps
                          # its transition ring for hours must not
                          # hold every dumped line in RAM. The exact
                          # count survives in Session.ring_line_total;
                          # only the stored excerpts are capped.

CLEAN = "CLEAN"            # W31END seen, no park episode
PARKED = "PARKED"          # at least one park episode
INCOMPLETE = "INCOMPLETE"  # neither parked nor cleanly ended


class Episode(object):
    """One dwell episode: consecutive samples with engdwell >= 2 s.

    kind is "park" (unexplained -- the engine stopped), "load"
    (the W31LIVE heartbeat watched load counters climb through
    it) or "stale" (raw engine counters moved while the stamp
    path was blind). Only "park" episodes make a session PARKED.
    """

    def __init__(self, start_idx):
        self.start_idx = start_idx      # index into Session.samples
        self.end_idx = start_idx
        self.start_t = None             # console ms
        self.end_t = None
        self.freeze_t = None            # console ms the stamp path
                                        # actually stopped: the first
                                        # sample's t minus its dwell,
                                        # set at creation in _parse
        self.peak_dwell = 0
        self.waypoint = None            # most-seen engwp in the episode
        self.ring_lines = []            # W31RING lines dumped for it
        self.kind = "park"
        self.desc = None                # load description, when the
                                        # heartbeat named one

    @property
    def duration_s(self):
        if self.start_t is None or self.end_t is None:
            return 0.0
        return max(0.0, (self.end_t - self.start_t) / 1000.0)


class Session(object):
    def __init__(self, path):
        self.path = path
        self.filename = os.path.basename(path)
        self.game = ""
        self.build = ""
        self.date = None                # datetime from the filename
        self.banner = ""                # build banner from W31HEAD
        self.core = None                # sampler core from W31HEAD
        self.line_count = 0
        self.duration_s = 0.0
        self.outcome = INCOMPLETE
        self.samples = []               # dicts: t, engdwell, engwp, seq,
                                        #        draws, engframes, net_sent,
                                        #        lines_before
        self.episodes = []              # park Episodes only
        self.load_episodes = []         # dwell episodes the
                                        # heartbeat explained as
                                        # loads (kind == "load")
        self.stale_episodes = []        # ...or as stamp-blind
                                        # spans (kind == "stale")
        self.load_time_s = 0.0          # total time loading
        self.stale_time_s = 0.0         # total witness-stale time
        self.live_entries = []          # parsed W31LIVE lines:
                                        # t, raw_sig, load_sig,
                                        # load_active, kind, desc
        self.gaps = []                  # (sample_index, lost_count)
        self.lost_packets = 0
        self.ring_line_total = 0
        self._parse_filename()
        self._parse()

    # -- identity ---------------------------------------------------

    def _parse_filename(self):
        import datetime
        m = CAPTURE_RE.match(self.filename)
        if not m:
            return
        ident, d, t = m.group(1), m.group(2), m.group(3)
        if "-" in ident:
            self.game, self.build = ident.split("-", 1)
        else:
            self.game = ident
        try:
            self.date = datetime.datetime.strptime(d + t, "%Y%m%d%H%M%S")
        except ValueError:
            self.date = None

    @property
    def tag(self):
        return "%s/%s" % (self.game, self.build) if self.game else "?"

    @property
    def date_str(self):
        return self.date.strftime("%Y-%m-%d %H:%M") if self.date else "?"

    # -- parsing ------------------------------------------------------

    def _parse(self):
        first_t = None
        last_t = None
        lines_before = 0
        ring_pending = []       # ring lines awaiting their episode
        current_ep = None
        wp_votes = {}
        try:
            fh = open(self.path, encoding="utf-8", errors="replace")
        except OSError:
            return
        with fh:
            for raw in fh:
                line = raw.rstrip("\r\n")
                if not line:
                    continue
                self.line_count += 1
                m = wcore.TAG_RE.match(line)
                record = line[m.end():] if m else line
                keyword, fields = wcore.parse_record(record)
                t = wcore.as_int(fields.get("t"))
                if keyword == "W31HEAD":
                    # build= is the last field and its value is the
                    # whole banner (spaces included) -- the generic
                    # key=value parse would keep only its first word
                    mb = re.search(r"\bbuild=(.*)$", record)
                    self.banner = mb.group(1) if mb else ""
                    self.core = wcore.as_int(fields.get("core"))
                    if t is not None and first_t is None:
                        first_t = t
                elif keyword == "W31":
                    if t is not None:
                        if first_t is None:
                            first_t = t
                        last_t = t
                    sample = {
                        "t": t,
                        "engdwell": wcore.as_int(fields.get("engdwell")),
                        "engwp": wcore.wp_name(fields.get("engwp")),
                        "seq": wcore.as_int(fields.get("seq")),
                        "draws": wcore.as_int(fields.get("draws")),
                        "engframes": wcore.as_int(fields.get("engframes")),
                        "net_sent": wcore.net_sent(fields),
                        "lines_before": lines_before,
                    }
                    lines_before = 0
                    idx = len(self.samples)
                    self.samples.append(sample)
                    dwell = sample["engdwell"] or 0
                    if dwell >= wcore.PARK_DWELL_MS:
                        if current_ep is None:
                            current_ep = Episode(idx)
                            current_ep.start_t = t
                            current_ep.freeze_t = t - dwell
                            wp_votes = {}
                            # ring lines dumped for THIS episode are
                            # emitted right after the crossing sample;
                            # any already-pending ones belong to it too
                            current_ep.ring_lines.extend(ring_pending)
                            ring_pending = []
                            self.episodes.append(current_ep)
                        current_ep.end_idx = idx
                        current_ep.end_t = t
                        current_ep.peak_dwell = max(
                            current_ep.peak_dwell, dwell)
                        wp = sample["engwp"]
                        if wp:
                            wp_votes[wp] = wp_votes.get(wp, 0) + 1
                            current_ep.waypoint = max(
                                wp_votes, key=wp_votes.get)
                    else:
                        current_ep = None
                elif keyword == "W31RING":
                    self.ring_line_total += 1
                    if current_ep is not None:
                        if len(current_ep.ring_lines) \
                                < RING_LINES_KEPT:
                            current_ep.ring_lines.append(line)
                    elif len(ring_pending) < RING_LINES_KEPT:
                        ring_pending.append(line)
                elif keyword == "W31LIVE":
                    info = wcore.parse_live(fields, record)
                    self.live_entries.append({
                        "t": t,
                        "raw_sig": info["raw_sig"],
                        "load_sig": info["load_sig"],
                        "load_active": info["load_active"],
                        "live_label": info.get("live_label"),
                        "kind": info["kind"],
                        "desc": info["desc"],
                    })
                    if t is not None:
                        if first_t is None:
                            first_t = t
                        last_t = t
                elif keyword == "W31END":
                    if t is not None:
                        last_t = t
                    self._saw_end = True
                else:
                    lines_before += 1
                    continue
                if keyword != "W31":
                    lines_before += 1
        if first_t is not None and last_t is not None:
            self.duration_s = max(0.0, (last_t - first_t) / 1000.0)
        # episodes that never got their ring dump because it trailed
        # the final sample keep whatever was attached; pending ring
        # lines with no episode still count in ring_line_total.
        # W31LIVE reclassification: an episode the heartbeat
        # explains is not a park. Without W31LIVE lines the lists
        # come back untouched.
        parks, loads, stales = _classify_episodes(
            self.episodes, self.live_entries,
            open_final=current_ep is not None)
        self.episodes = parks
        self.load_episodes = loads
        self.stale_episodes = stales
        self.load_time_s = sum(ep.duration_s for ep in loads)
        self.stale_time_s = sum(ep.duration_s for ep in stales)
        self.gaps = wcore.gap_events_for_samples(self.samples)
        self.lost_packets = sum(n for _i, n in self.gaps)
        if self.episodes:
            self.outcome = PARKED
        elif getattr(self, "_saw_end", False):
            self.outcome = CLEAN

    # -- index record ---------------------------------------------------

    def index_record(self):
        return {
            "filename": self.filename,
            "game": self.game,
            "build": self.build,
            "date": self.date.isoformat() if self.date else None,
            "banner": self.banner,
            "core": self.core,
            "line_count": self.line_count,
            "duration_s": self.duration_s,
            "outcome": self.outcome,
            "episodes": len(self.episodes),
            "load_episodes": len(self.load_episodes),
            "load_time_s": round(self.load_time_s, 1),
            "lost_packets": self.lost_packets,
        }


# ------------------------------------------------------------------
# W31LIVE episode classification.
#
# A dwell episode is the library's shape for "the samples sat at
# one waypoint with dwell >= 2 s" -- which, since Sam B32, is known
# to be exactly what a healthy load looks like from the stamp path
# alone. The heartbeat lines in the same capture are the appeal:
# if load counters changed across the episode's span, it was a
# load; if only raw engine counters changed, the engine was alive
# in a stamp-blind span; if nothing in the heartbeat moved either,
# it stays a park.
# ------------------------------------------------------------------

_EVIDENCE_SLACK_MS = 1000     # window padding around an episode's
                              # span when gathering heartbeat lines


def _episode_evidence(ep, timed_entries):
    """(load_moved, raw_moved, desc, labels) for one candidate
    episode.

    timed_entries: the capture's W31LIVE entries with console
    times, in file order. A family's counters "moved" when the
    signatures among the EVIDENCE entries are not all identical.
    Evidence entries are the window's entries at or after the
    moment the stamp path actually stopped (ep.freeze_t: the
    first dwell sample's t minus its dwell) -- the offline form
    of the live machine's bracket rule, which counts a change
    as proof of life only when both sides of it sit inside the
    span.

    The pre-freeze entries are context (they name the load),
    never evidence: the change INTO a freeze -- counters
    climbing, then frozen -- straddles every real park's
    boundary, and an earlier version of this function compared
    against the pre-span baseline, so that straddle read as
    "the raw counters moved" and B33's genuine terminal park
    (5:28 at HK_MENUGATE, live=STILL throughout) filed as
    witness-stale time with zero park episodes. The console's
    own live= labels in the span ride along in `labels`: MOVE
    is movement evidence in its own right, and the terminal
    rule in _classify_episodes trusts a final STILL.
    """
    if not timed_entries or ep.start_t is None:
        return (False, False, None, [])
    start = ep.start_t - wcore.PARK_DWELL_MS
    end = ep.end_t if ep.end_t is not None else ep.start_t
    lo = start - _EVIDENCE_SLACK_MS
    hi = end + _EVIDENCE_SLACK_MS
    window = [e for e in timed_entries if lo <= e["t"] <= hi]
    freeze_t = ep.freeze_t
    if freeze_t is None:
        freeze_t = start
    evidence = [e for e in window if e["t"] >= freeze_t]
    if not evidence:
        evidence = window

    def moved(key):
        sigs = [e[key] for e in evidence if e.get(key) is not None]
        return len(set(sigs)) >= 2

    desc = None
    for entry in reversed(window):
        if entry.get("desc"):
            desc = entry["desc"]
            break
    if desc is None:
        # a worded kind can stand in for a description; a numeric
        # kind (B33's loadkind is a 0|1|2 code) cannot
        for entry in reversed(window):
            kind = entry.get("kind")
            if kind and not str(kind).isdigit():
                desc = kind
                break
    load_active_seen = any(e.get("load_active") for e in window)
    labels = [e["live_label"] for e in window
              if e.get("live_label")]
    return (moved("load_sig") and load_active_seen,
            moved("raw_sig"), desc, labels)


def _classify_episodes(episodes, live_entries, open_final=False):
    """Split candidate dwell episodes into (parks, loads, stales),
    stamping kind/desc on the episodes it reclassifies.

    open_final: the capture ends inside the last episode (the
    stream stopped mid-dwell -- a power-off, not a recovery).
    For that episode the TERMINAL RULE applies: if the
    heartbeat's own final word in the span is STILL, the
    episode closes as a park with its full duration. The stream
    ending is the episode closing; it is not evidence the
    witness went blind, and stale time must not swallow a
    genuine terminal park (the B33 verdict's correction)."""
    timed = [e for e in live_entries if e.get("t") is not None]
    if not timed:
        return (list(episodes), [], [])
    parks, loads, stales = [], [], []
    last = len(episodes) - 1
    for i, ep in enumerate(episodes):
        load_moved, raw_moved, desc, labels = _episode_evidence(
            ep, timed)
        terminal = open_final and i == last
        if load_moved:
            ep.kind = "load"
            ep.desc = desc
            loads.append(ep)
        elif terminal and labels and labels[-1] == "STILL" \
                and not raw_moved:
            parks.append(ep)
        elif raw_moved or "MOVE" in labels:
            ep.kind = "stale"
            stales.append(ep)
        else:
            parks.append(ep)
    return (parks, loads, stales)


class SessionLibrary(object):
    """Scans a captures folder and keeps an index of its sessions."""

    def __init__(self, folder):
        self.folder = folder
        self.sessions = []          # Session objects, newest first
        self._index_path = os.path.join(folder, INDEX_NAME)
        self._cache = {}
        self._load_cache()

    def _load_cache(self):
        try:
            with open(self._index_path, encoding="utf-8") as fh:
                self._cache = json.load(fh)
        except (OSError, ValueError):
            self._cache = {}

    def _save_cache(self):
        try:
            with open(self._index_path, "w", encoding="utf-8") as fh:
                json.dump(self._cache, fh, indent=1, sort_keys=True)
        except OSError:
            pass

    def scan(self):
        """(Re)scan the folder; returns the session list.

        Every capture is fully parsed on every scan, deliberately:
        the library's consumers (timeline, digest, compare) need a
        session's samples and episodes, not just its index record,
        so the index is a summary cache for other readers -- not a
        parse shortcut. Parsing streams line by line, so a scan's
        memory is one session's series at a time, not the folder's.
        """
        found = []
        try:
            names = sorted(os.listdir(self.folder))
        except OSError:
            names = []
        current = {}
        for name in names:
            if not CAPTURE_RE.match(name):
                continue
            path = os.path.join(self.folder, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            key = "%s|%d|%d" % (name, int(st.st_mtime), st.st_size)
            sess = Session(path)
            current[key] = sess.index_record()
            found.append(sess)
        # The cache is REPLACED by this scan's records, never just
        # added to: a key embeds mtime+size, so every growth of a
        # live capture (and every deleted capture) used to orphan
        # its previous key in witness-index.json forever -- the
        # file grew without bound across a long season and every
        # scan rewrote all of it. Pruning to what is on disk now
        # keeps it at one record per capture.
        dirty = current != self._cache
        self._cache = current
        if dirty:
            self._save_cache()
        found.sort(key=lambda s: (s.date is not None, s.date),
                   reverse=True)
        self.sessions = found
        return found

    def search(self, text):
        """Filter sessions by a substring over game/build/date/banner."""
        if not text:
            return list(self.sessions)
        q = text.lower()
        out = []
        for s in self.sessions:
            hay = "%s %s %s %s" % (s.game, s.build, s.date_str, s.banner)
            if q in hay.lower():
                out.append(s)
        return out
