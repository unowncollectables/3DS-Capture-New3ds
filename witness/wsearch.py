"""THE WITNESS -- full-text search across every capture.

The library's metadata search answers "which session was that?";
this answers "where did SWAP_RET first freeze?" or "which runs
mention the flyover?" -- a free-text sweep over the raw capture
lines themselves: waypoint names, tags, banner words, Nate's own
words if they ever land in a stream. Hits come back as
(session, line_number, line_text) so the UI can show the line in
context and jump to its session.

Deliberately a plain substring sweep, case-insensitive: captures
are megabytes, a scan is a second, and an index that can rot is
worse than a scan that can't. No Tkinter.
"""

import os

import wsessions


class Hit(object):
    def __init__(self, session, line_no, text):
        self.session = session      # wsessions.Session
        self.line_no = line_no      # 1-based, as an editor counts
        self.text = text

    @property
    def filename(self):
        return self.session.filename

    def __repr__(self):
        return "<Hit %s:%d>" % (self.filename, self.line_no)


def search_captures(sessions, query, max_hits=300):
    """Scan the given sessions' capture files for `query`
    (case-insensitive substring). Returns (hits, truncated):
    hits is a list of Hit in session order, file order within a
    session; truncated is True when max_hits cut the list short.
    Files that vanish mid-scan are skipped, never fatal."""
    q = (query or "").strip().lower()
    if not q:
        return [], False
    hits = []
    for sess in sessions:
        try:
            fh = open(sess.path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line_no, raw in enumerate(fh, 1):
                line = raw.rstrip("\r\n")
                if q in line.lower():
                    hits.append(Hit(sess, line_no, line))
                    if len(hits) >= max_hits:
                        return hits, True
    return hits, False


def search_folder(folder, query, max_hits=300):
    """Convenience: scan the folder's library, then search it."""
    lib = wsessions.SessionLibrary(folder)
    return search_captures(lib.scan(), query, max_hits=max_hits)
