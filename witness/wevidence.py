"""THE WITNESS -- verdicts, summaries, and one-click evidence.

Nate's workflow is dropping results into chat, and his eyes are
the verdict. This module is the storage + text layer for both:

  * VerdictStore -- his per-session verdict (Works / Locked up /
    Crashed, plus a one-line note), kept in a sidecar JSON in the
    captures folder, keyed by capture filename. A sidecar, not the
    session index: the index is a parse cache that gets rebuilt,
    while a verdict is testimony -- it must survive re-parses and
    never be recomputed away.
  * format_summary -- the plain-words summary for the clipboard:
    game, build, duration, outcome in plain words, last waypoint
    (plain phase; the raw name rides along for Ghost), packets
    lost, and Nate's verdict when he has given one.
  * export_bundle -- one zip in the captures folder holding the
    capture itself and a summary.txt: the whole evidence for a
    session, in one file he can drop into chat.

No Tkinter here: the selftest exercises all of it headless.
"""

import datetime
import json
import os
import zipfile

import wcore
import wphases
import wsessions

VERDICTS_NAME = "witness-verdicts.json"

WORKS = "works"
LOCKED = "locked"
CRASHED = "crashed"

VERDICT_LABELS = {
    WORKS: "Works",
    LOCKED: "Locked up",
    CRASHED: "Crashed",
}

_OUTCOME_PLAIN = {
    wsessions.CLEAN: "ended clean",
    wsessions.PARKED: "locked up (the engine parked)",
    wsessions.INCOMPLETE: "no clean ending recorded",
}


def plain_outcome(outcome):
    return _OUTCOME_PLAIN.get(outcome, outcome or "unknown")


def format_duration(seconds):
    """'12 s', '3 min 05 s', '1 h 02 min' -- loads get timed, so
    durations are always spelled out, never a bare decimal."""
    if seconds is None:
        return "unknown duration"
    seconds = int(round(seconds))
    if seconds < 60:
        return "%d s" % seconds
    if seconds < 3600:
        return "%d min %02d s" % (seconds // 60, seconds % 60)
    return "%d h %02d min" % (seconds // 3600, (seconds % 3600) // 60)


class VerdictStore(object):
    """Per-capture verdicts, persisted in the captures folder."""

    def __init__(self, folder):
        self.folder = folder
        self.path = os.path.join(folder, VERDICTS_NAME)
        self._records = {}
        self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                self._records = data
        except (OSError, ValueError):
            self._records = {}

    def _save(self):
        try:
            with open(self.path, "w", encoding="utf-8") as fh:
                json.dump(self._records, fh, indent=1, sort_keys=True)
        except OSError:
            pass

    def get(self, filename):
        """The verdict record for a capture filename, or None.
        A record is {verdict, note, set_at}."""
        if not filename:
            return None
        rec = self._records.get(os.path.basename(filename))
        return rec if isinstance(rec, dict) else None

    def set(self, filename, verdict, note=""):
        """Record (or clear, with verdict=None) Nate's verdict."""
        if not filename:
            return
        name = os.path.basename(filename)
        if verdict is None:
            self._records.pop(name, None)
        else:
            self._records[name] = {
                "verdict": verdict,
                "note": note or "",
                "set_at": datetime.datetime.now().isoformat(
                    timespec="seconds"),
            }
        self._save()

    def verdict_of(self, filename):
        rec = self.get(filename)
        return rec.get("verdict") if rec else None


# ------------------------------------------------------------------
# Summaries
# ------------------------------------------------------------------

def format_summary(game=None, build=None, banner=None, date_str=None,
                   duration_s=None, outcome=None, last_waypoint=None,
                   lost_packets=0, gap_events=0, line_count=None,
                   verdict_rec=None, load_time_s=None):
    """The clipboard summary: plain words first, raw names kept.

    Every field is optional; what's missing is simply left out, so
    the live view (no Session object yet) and the library (full
    record) share this one formatter.
    """
    title = " / ".join(x for x in (game, build) if x) or "session"
    lines = ["THE WITNESS -- %s" % title]
    if banner:
        lines.append(banner)
    if date_str:
        lines.append("When: %s" % date_str)
    lines.append("Ran: %s" % format_duration(duration_s))
    if outcome:
        lines.append("Outcome: %s" % plain_outcome(outcome))
    if load_time_s:
        lines.append("Time loading: %s" % format_duration(load_time_s))
    if last_waypoint:
        lines.append("Last seen: %s (%s)"
                     % (wphases.plain_waypoint(last_waypoint),
                        last_waypoint))
    if line_count:
        lines.append("Witness lines: %d" % line_count)
    if lost_packets:
        lines.append("Packets lost: %d in %d gap(s)"
                     % (lost_packets, gap_events))
    else:
        lines.append("Packets lost: none")
    if verdict_rec and verdict_rec.get("verdict"):
        label = VERDICT_LABELS.get(verdict_rec["verdict"],
                                   verdict_rec["verdict"])
        note = (verdict_rec.get("note") or "").strip()
        lines.append("Nate's verdict: %s%s"
                     % (label, (" -- " + note) if note else ""))
    else:
        lines.append("Nate's verdict: not set")
    return "\n".join(lines)


def summary_for_session(session, verdicts=None):
    """Summary text for a library Session (+ its stored verdict)."""
    rec = None
    if verdicts is not None:
        rec = verdicts.get(session.filename)
    last_wp = None
    for sample in reversed(session.samples):
        if sample.get("engwp"):
            last_wp = sample["engwp"]
            break
    if last_wp is None and session.episodes:
        last_wp = session.episodes[-1].waypoint
    return format_summary(
        game=session.game, build=session.build, banner=session.banner,
        date_str=session.date_str, duration_s=session.duration_s,
        outcome=session.outcome, last_waypoint=last_wp,
        lost_packets=session.lost_packets,
        gap_events=len(session.gaps), line_count=session.line_count,
        verdict_rec=rec,
        load_time_s=getattr(session, "load_time_s", None) or None)


# ------------------------------------------------------------------
# Export bundle
# ------------------------------------------------------------------

def export_bundle(session, verdicts=None, dest_dir=None):
    """Zip the capture + its summary.txt into the captures folder.

    Returns the bundle path. The zip name keeps the standing
    pattern's identity (game, build, session timestamp) so a
    bundle dropped into chat still says which run it is.
    """
    dest_dir = dest_dir or os.path.dirname(session.path)
    stem = os.path.splitext(session.filename)[0]
    path = os.path.join(dest_dir, stem + "-bundle.zip")
    summary = summary_for_session(session, verdicts)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(session.path, arcname=session.filename)
        zf.writestr("summary.txt", summary + "\n")
    return path
