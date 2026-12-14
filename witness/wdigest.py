"""THE WITNESS -- the verdict digest: a one-page evidence document.

The digest is the first thing Ghost reads in every verdict. It is
computed entirely from a parsed Session (wsessions) -- that is,
from the capture file on disk -- never from live receiver state,
so what it says is exactly what the stored evidence supports and
it can be rebuilt for any old capture at any time.

Sections, in order: the plain summary (the same text Nate sees,
via wevidence.summary_for_session), the session facts (including
the time-loading figure when the capture's W31LIVE heartbeat
recorded loads), the park episodes with wall-clock and session
times, the loading episodes the heartbeat explained, the
packet-loss accounting (including the worst single gap and the
worst 60-second window), a phase timeline built from the samples'
waypoints in plain language, and the transition-ring excerpts for
each episode.

Every session time is relative to the first sample's console
timestamp. A digest must never raise on a weird capture: missing
or None fields degrade to "unknown" wording instead.

No Tkinter here: this module imports and runs headless.
"""

import datetime
import os

import wevidence
import wphases


# ------------------------------------------------------------------
# Helpers -- all defensive: a weird capture degrades, never raises.
# ------------------------------------------------------------------

def _samples(session):
    try:
        return list(getattr(session, "samples", None) or [])
    except Exception:
        return []


def _first_sample_t(session):
    """Console t (ms) of the first sample that has one, else None."""
    for sample in _samples(session):
        try:
            t = sample.get("t")
        except Exception:
            continue
        if t is not None:
            return t
    return None


def _rel_s(t, first_t):
    """Session time in seconds of console t, relative to first_t."""
    if t is None or first_t is None:
        return None
    try:
        return max(0.0, (t - first_t) / 1000.0)
    except Exception:
        return None


def _fmt_rel(t, first_t):
    rel = _rel_s(t, first_t)
    if rel is None:
        return "unknown"
    return "%.1f s" % rel


def _sample_t(session, idx):
    samples = _samples(session)
    try:
        if idx is None or idx < 0 or idx >= len(samples):
            return None
        return samples[idx].get("t")
    except Exception:
        return None


# ------------------------------------------------------------------
# Sections
# ------------------------------------------------------------------

def _header(session):
    title = " / ".join(
        x for x in (getattr(session, "game", None),
                    getattr(session, "build", None)) if x) or "session"
    lines = ["THE WITNESS -- VERDICT DIGEST", title]
    banner = getattr(session, "banner", None)
    if banner:
        lines.append(banner)
    return lines


def _session_facts(session):
    lines = ["", "SESSION FACTS"]
    lines.append("Date: %s" % (getattr(session, "date_str", None)
                               or "?"))
    try:
        duration = getattr(session, "duration_s", None)
    except Exception:
        duration = None
    lines.append("Duration: %s" % wevidence.format_duration(duration))
    try:
        load_time = getattr(session, "load_time_s", None) or 0
    except Exception:
        load_time = 0
    if load_time > 0:
        lines.append("Time loading: %s"
                     % wevidence.format_duration(load_time))
    try:
        stale_time = getattr(session, "stale_time_s", None) or 0
    except Exception:
        stale_time = 0
    if stale_time > 0:
        lines.append("Witness-stale time: %s (engine alive, "
                     "stamp path blind)"
                     % wevidence.format_duration(stale_time))
    lines.append("Lines: %s" % (getattr(session, "line_count", None)
                                if getattr(session, "line_count", None)
                                is not None else "unknown"))
    lines.append("Samples: %d" % len(_samples(session)))
    core = getattr(session, "core", None)
    if core is not None:
        lines.append("Sampler core: %s" % core)
    outcome = getattr(session, "outcome", None)
    lines.append("Outcome: %s" % wevidence.plain_outcome(outcome))
    return lines


def _episodes(session, first_t):
    lines = ["", "EPISODES"]
    try:
        episodes = list(getattr(session, "episodes", None) or [])
    except Exception:
        episodes = []
    if not episodes:
        lines.append("Episodes: none -- the engine never parked.")
        return lines
    date = getattr(session, "date", None)
    for i, ep in enumerate(episodes, 1):
        start_t = getattr(ep, "start_t", None)
        end_t = getattr(ep, "end_t", None)
        if date is not None and start_t is not None and first_t is not None:
            try:
                wall = date + datetime.timedelta(
                    seconds=(start_t - first_t) / 1000.0)
                wall_str = wall.strftime("%H:%M:%S")
            except Exception:
                wall_str = "wall clock unknown"
        else:
            wall_str = "wall clock unknown"
        try:
            duration_s = ep.duration_s
        except Exception:
            duration_s = None
        if duration_s is None:
            if start_t is not None and end_t is not None:
                try:
                    duration_s = max(0.0, (end_t - start_t) / 1000.0)
                except Exception:
                    duration_s = 0.0
            else:
                duration_s = 0.0
        peak = getattr(ep, "peak_dwell", None) or 0
        try:
            peak_str = wevidence.format_duration(peak / 1000.0)
        except Exception:
            peak_str = "unknown"
        waypoint = getattr(ep, "waypoint", None) or "unknown"
        lines.append(
            "Episode %d: wall clock %s, session %s to %s, "
            "duration %s, peak dwell %s, frozen at %s (%s)"
            % (i, wall_str, _fmt_rel(start_t, first_t),
               _fmt_rel(end_t, first_t),
               wevidence.format_duration(duration_s), peak_str,
               waypoint, wphases.plain_waypoint(waypoint)))
    return lines


def _loading(session, first_t):
    """The LOADING section: dwell episodes the W31LIVE heartbeat
    explained as loads. Emitted only when the capture has any --
    digests of older captures keep their shape."""
    try:
        loads = list(getattr(session, "load_episodes", None) or [])
    except Exception:
        loads = []
    if not loads:
        return []
    lines = ["", "LOADING"]
    for i, ep in enumerate(loads, 1):
        start_t = getattr(ep, "start_t", None)
        end_t = getattr(ep, "end_t", None)
        try:
            duration_s = ep.duration_s
        except Exception:
            duration_s = None
        if duration_s is None and start_t is not None \
                and end_t is not None:
            try:
                duration_s = max(0.0, (end_t - start_t) / 1000.0)
            except Exception:
                duration_s = 0.0
        desc = getattr(ep, "desc", None) or "load"
        lines.append(
            "Load %d: session %s to %s, duration %s — %s"
            % (i, _fmt_rel(start_t, first_t),
               _fmt_rel(end_t, first_t),
               wevidence.format_duration(duration_s or 0.0), desc))
    return lines


def _worst_window(session, gaps, first_t):
    """Worst 60-second window over gap events.

    gaps: (sample_index, lost_count) pairs; each event's time is
    its sample's console t. Returns (max_lost, window_start_t) or
    (0, None) when no timed gap events exist. Sliding window: for
    each event as the window start, sum the lost counts of events
    whose times fall within the following 60 s (inclusive).
    """
    # The sample list is fetched ONCE here: _sample_t() re-copies
    # the session's whole sample list per call, so resolving every
    # gap event through it cost O(samples x gaps) list copies on a
    # big capture (a Sam session runs ~14k lines) for a lookup that
    # is a single index into the same list.
    samples = _samples(session)
    events = []
    for idx, lost in gaps:
        t = None
        try:
            if idx is not None and 0 <= idx < len(samples):
                t = samples[idx].get("t")
        except Exception:
            t = None
        if t is None or lost is None:
            continue
        try:
            events.append((t, int(lost)))
        except Exception:
            continue
    events.sort(key=lambda e: e[0])
    if not events:
        return 0, None
    best = 0
    best_start = None
    window_sum = 0
    j = 0
    for i in range(len(events)):
        if j < i:
            j = i
            window_sum = 0
        while j < len(events) and events[j][0] - events[i][0] <= 60000:
            window_sum += events[j][1]
            j += 1
        if window_sum > best:
            best = window_sum
            best_start = events[i][0]
        window_sum -= events[i][1]
    return best, best_start


def _packet_loss(session, first_t):
    lines = ["", "PACKET LOSS"]
    try:
        total = getattr(session, "lost_packets", None) or 0
    except Exception:
        total = 0
    try:
        gaps = list(getattr(session, "gaps", None) or [])
    except Exception:
        gaps = []
    if not total and not gaps:
        lines.append("Packet loss: none.")
        return lines
    lines.append("Packets lost: %s in %d gap(s)" % (total, len(gaps)))
    # worst single gap
    valid = []
    for idx, lost in gaps:
        if lost is None:
            continue
        valid.append((idx, lost))
    if valid:
        worst_idx, worst_lost = max(valid, key=lambda g: g[1])
        worst_t = _sample_t(session, worst_idx)
        lines.append("Worst single gap: %s packet(s) at session %s"
                     % (worst_lost, _fmt_rel(worst_t, first_t)))
    best, best_start = _worst_window(session, gaps, first_t)
    if best_start is not None:
        lines.append("Worst 60 s window: %d packet(s) lost, "
                     "window starting at session %s"
                     % (best, _fmt_rel(best_start, first_t)))
    else:
        lines.append("Worst 60 s window: unknown "
                     "(gap events have no sample times)")
    return lines


def _phase_timeline(session, first_t):
    lines = ["", "PHASE TIMELINE"]
    samples = _samples(session)
    usable = []
    for sample in samples:
        try:
            t = sample.get("t")
            wp = sample.get("engwp")
        except Exception:
            continue
        if t is None or not wp:
            continue
        usable.append((t, wp))
    if not usable:
        lines.append("Phase timeline: no samples.")
        return lines
    # group consecutive samples by plain phase
    raw_spans = []
    for t, wp in usable:
        phase = wphases.plain_waypoint(wp)
        if raw_spans and raw_spans[-1]["phase"] == phase:
            span = raw_spans[-1]
            span["end_t"] = t
            span["count"] += 1
            span["votes"][wp] = span["votes"].get(wp, 0) + 1
        else:
            raw_spans.append({
                "phase": phase, "start_t": t, "end_t": t,
                "count": 1, "votes": {wp: 1},
            })
    # merge tiny spans (<2 samples AND <1 s) into the previous span
    spans = []
    for span in raw_spans:
        try:
            span_s = max(0.0, (span["end_t"] - span["start_t"]) / 1000.0)
        except Exception:
            span_s = 0.0
        if spans and span["count"] < 2 and span_s < 1.0:
            prev = spans[-1]
            prev["end_t"] = span["end_t"]
            prev["count"] += span["count"]
            for wp, n in span["votes"].items():
                prev["votes"][wp] = prev["votes"].get(wp, 0) + n
        else:
            spans.append(span)
    for span in spans:
        dominant = None
        best = -1
        for wp, n in span["votes"].items():
            if n > best:
                best = n
                dominant = wp
        lines.append("%s to %s: %s (mostly %s)"
                     % (_fmt_rel(span["start_t"], first_t),
                        _fmt_rel(span["end_t"], first_t),
                        span["phase"], dominant or "unknown"))
    return lines


def _ring_excerpts(session):
    lines = ["", "RING EXCERPTS"]
    try:
        episodes = list(getattr(session, "episodes", None) or [])
    except Exception:
        episodes = []
    if not episodes:
        lines.append("Ring excerpts: none -- no episodes.")
        return lines
    for i, ep in enumerate(episodes, 1):
        waypoint = getattr(ep, "waypoint", None) or "unknown"
        lines.append("Episode %d -- %s (%s)"
                     % (i, waypoint, wphases.plain_waypoint(waypoint)))
        try:
            ring = list(getattr(ep, "ring_lines", None) or [])
        except Exception:
            ring = []
        if not ring:
            lines.append("(no transition-ring lines were captured "
                         "for this episode)")
            continue
        for line in ring[:40]:
            lines.append(str(line))
        if len(ring) > 40:
            lines.append("... (%d more)" % (len(ring) - 40))
    return lines


# ------------------------------------------------------------------
# Public API
# ------------------------------------------------------------------

def build_digest(session, verdicts=None):
    """The full verdict digest text for a parsed Session."""
    first_t = _first_sample_t(session)
    lines = []
    lines.extend(_header(session))
    lines.append("")
    lines.append("PLAIN SUMMARY")
    try:
        lines.append(wevidence.summary_for_session(session, verdicts))
    except Exception:
        lines.append("Summary: unavailable.")
    lines.extend(_session_facts(session))
    lines.extend(_episodes(session, first_t))
    lines.extend(_loading(session, first_t))
    lines.extend(_packet_loss(session, first_t))
    lines.extend(_phase_timeline(session, first_t))
    lines.extend(_ring_excerpts(session))
    return "\n".join(lines)


def write_digest(session, verdicts=None, dest_dir=None):
    """Write "<capture-stem>-digest.txt" beside the capture (or in
    dest_dir) and return its path."""
    if dest_dir is None:
        path = getattr(session, "path", None) or ""
        dest_dir = os.path.dirname(path) or "."
    filename = getattr(session, "filename", None) \
        or os.path.basename(getattr(session, "path", "") or "capture.log")
    stem = os.path.splitext(filename)[0]
    out = os.path.join(dest_dir, stem + "-digest.txt")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(build_digest(session, verdicts) + "\n")
    return out
