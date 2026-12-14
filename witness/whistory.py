"""THE WITNESS -- build history: the programme's testing memory.

Sessions answer "what happened in that run?"; history answers
"what has build 31 done across all its runs -- and did the new
build park at the same place as the old one?" This module is the
data layer: sessions grouped game -> build -> runs, and the
normalized dwell series the compare view overlays.

Pure functions over wsessions.Session objects (+ a VerdictStore
for Nate's verdicts). No Tkinter.
"""

import wevidence


def session_row(session, verdicts=None):
    """One history row: everything the builds table shows."""
    rec = verdicts.get(session.filename) if verdicts else None
    verdict = None
    if rec and rec.get("verdict"):
        verdict = wevidence.VERDICT_LABELS.get(rec["verdict"],
                                               rec["verdict"])
    return {
        "filename": session.filename,
        "path": session.path,
        "date_str": session.date_str,
        "duration_s": session.duration_s,
        "outcome": session.outcome,
        "outcome_plain": wevidence.plain_outcome(session.outcome),
        "episodes": len(session.episodes),
        "lost_packets": session.lost_packets,
        "line_count": session.line_count,
        "verdict": verdict,
        "session": session,
    }


def build_history(sessions, verdicts=None):
    """{game: {build: [row, ...]}} -- games and builds sorted by
    name, runs newest first (the library's own order within a
    build is preserved by grouping, not re-sorted)."""
    games = {}
    for sess in sessions:
        row = session_row(sess, verdicts)
        games.setdefault(sess.game or "?", {}) \
             .setdefault(sess.build or "?", []).append(row)
    out = {}
    for game in sorted(games):
        builds = {}
        for build in sorted(games[game]):
            builds[build] = games[game][build]
        out[game] = builds
    return out


def game_summary(history, game):
    """One line per game for the history header: builds tested,
    runs, parks, Nate's latest verdict per build is in the rows."""
    builds = history.get(game, {})
    runs = sum(len(rows) for rows in builds.values())
    parks = sum(r["episodes"] for rows in builds.values()
                for r in rows)
    return "%s -- %d build(s), %d run(s), %d park episode(s)" % (
        game, len(builds), runs, parks)


def dwell_series(session):
    """[(t_rel_s, dwell_ms)] for the compare overlay: session-time
    in seconds from the first sample, dwell as recorded. Sessions
    being compared rarely share a console clock; relative time is
    the only honest axis."""
    pts = []
    t0 = None
    for s in session.samples:
        if s.get("t") is None or s.get("engdwell") is None:
            continue
        if t0 is None:
            t0 = s["t"]
        pts.append(((s["t"] - t0) / 1000.0, s["engdwell"]))
    return pts


def park_points(session):
    """[(t_rel_s, waypoint)] -- where this session parked, on the
    compare view's axis, so 'same place?' reads off the graph."""
    t0 = None
    for s in session.samples:
        if s.get("t") is not None:
            t0 = s["t"]
            break
    if t0 is None:
        return []
    return [((ep.start_t - t0) / 1000.0, ep.waypoint)
            for ep in session.episodes if ep.start_t is not None]


def compare_verdict(a, b):
    """The one-line answer to 'did it park at the same place?':
    compares two sessions' episode waypoints and counts."""
    def places(sess):
        return [ep.waypoint for ep in sess.episodes if ep.waypoint]
    pa, pb = places(a), places(b)
    if not pa and not pb:
        return "neither run parked"
    if not pa:
        return "%s never parked; %s parked at %s" % (
            a.tag, b.tag, ", ".join(pb))
    if not pb:
        return "%s parked at %s; %s never parked" % (
            a.tag, ", ".join(pa), b.tag)
    if set(pa) == set(pb):
        return "same park place(s): %s" % ", ".join(sorted(set(pa)))
    return "different parks: %s at %s -- %s at %s" % (
        a.tag, ", ".join(pa), b.tag, ", ".join(pb))
