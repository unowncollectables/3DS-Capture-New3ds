"""THE WITNESS -- the Ghost Packet: one zip with the whole evidence.

Where wevidence.export_bundle is Nate's quick drop (capture +
summary), the Ghost Packet is the complete verdict handoff: the
capture itself, the verdict digest (wdigest -- the one-page
evidence document Ghost reads first), the plain summary, Nate's
verdict record when he has given one, and any screenshot frames
the caller points it at. One file, named for the run it holds:

    ghostpacket-<GAME>-<BUILD>-<YYYYMMDD-HHMMSS>.zip

Everything in it is computed from the parsed Session, never from
live receiver state -- the same rule the digest follows.

No Tkinter here: this module imports and runs headless.
"""

import os
import zipfile

import wcore
import wdigest
import wevidence


def ghost_packet_name(session):
    """The packet's filename for a parsed Session.

    Game and build are sanitized with wcore.safe, the same rule the
    capture filenames follow. The timestamp is the session's date
    (which the Session parsed from the capture filename); a session
    with no readable date is named "unknown-date" rather than
    guessing one.
    """
    game = wcore.safe(getattr(session, "game", None) or "unknown")
    build = wcore.safe(getattr(session, "build", None) or "unknown")
    date = getattr(session, "date", None)
    if date is not None:
        try:
            stamp = date.strftime("%Y%m%d-%H%M%S")
        except Exception:
            stamp = "unknown-date"
    else:
        stamp = "unknown-date"
    return "ghostpacket-%s-%s-%s.zip" % (game, build, stamp)


def _verdict_record(session, verdicts):
    if verdicts is None:
        return None
    try:
        rec = verdicts.get(getattr(session, "filename", None))
    except Exception:
        return None
    return rec if isinstance(rec, dict) else None


def _verdict_text(rec):
    """verdict.txt: Nate's label, his note, and when he set it."""
    key = rec.get("verdict")
    label = wevidence.VERDICT_LABELS.get(key, key or "unknown")
    lines = ["Nate's verdict: %s" % label]
    note = (rec.get("note") or "").strip()
    if note:
        lines.append("Note: %s" % note)
    set_at = rec.get("set_at")
    if set_at:
        lines.append("Set at: %s" % set_at)
    return "\n".join(lines)


def make_ghost_packet(session, verdicts=None, frames_dir=None,
                      dest_dir=None):
    """Build the Ghost Packet zip and return its path.

    Contents: the capture file (under its own basename),
    digest.txt, summary.txt, verdict.txt only when a verdict
    record exists for the session, and -- when frames_dir is an
    existing directory -- every file in it under frames/<basename>.
    dest_dir defaults to the capture's folder.
    """
    if dest_dir is None:
        dest_dir = os.path.dirname(
            getattr(session, "path", "") or "") or "."
    path = os.path.join(dest_dir, ghost_packet_name(session))
    digest = wdigest.build_digest(session, verdicts)
    summary = wevidence.summary_for_session(session, verdicts)
    rec = _verdict_record(session, verdicts)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(session.path, arcname=session.filename)
        zf.writestr("digest.txt", digest + "\n")
        zf.writestr("summary.txt", summary + "\n")
        if rec is not None and rec.get("verdict"):
            zf.writestr("verdict.txt", _verdict_text(rec) + "\n")
        if frames_dir and os.path.isdir(frames_dir):
            for name in sorted(os.listdir(frames_dir)):
                full = os.path.join(frames_dir, name)
                if os.path.isfile(full):
                    zf.write(full, arcname="frames/%s" % name)
    return path
