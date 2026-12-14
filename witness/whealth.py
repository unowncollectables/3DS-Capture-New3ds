"""THE WITNESS -- live stream health, per tag.

A bad night has two possible authors: the game, or Nate's Wi-Fi.
The three-state model already separates them at the extremes (a
frozen engine with packets flowing is CRASHED; a silent stream is
DISCONNECTED), but the grey area -- a rough network quietly eating
datagrams while the game runs fine -- needs numbers. This tracker
is those numbers:

  * rate     datagrams received per second over the window
  * loss_pct datagrams the console sent that never arrived, as a
             percentage of everything it sent in the window
             (from the console's own net= counters, via the core's
             gap accounting -- never guessed from arrival times)
  * quality  good / rough / bad / silent -- the one-word read

The UI feeds it the tag's counters about once a second; all the
math is here, pure and clock-injected, so the selftest can drive
it with a fake clock. No Tkinter.
"""

from collections import deque

WINDOW_S = 15.0        # the read covers roughly the last 15 s
MIN_SPAN_S = 3.0       # ...but says "warming up" under ~3 s of data

GOOD = "good"
ROUGH = "rough"
BAD = "bad"
SILENT = "silent"
WARMING = "warming up"

# loss thresholds, percent of sent datagrams in the window
ROUGH_AT = 1.0
BAD_AT = 5.0


class HealthTracker(object):
    """Samples (now, received_lines, lost_packets) and reads the
    recent window. `received_lines` counts every filed line (each
    was one datagram); `lost_packets` is the core's cumulative
    gap-accounted loss for the tag."""

    def __init__(self, window_s=WINDOW_S):
        self.window_s = window_s
        self._points = deque()     # (now, lines, lost), monotonic

    def note(self, now, lines, lost):
        if self._points and self._points[-1][0] == now:
            self._points[-1] = (now, lines, lost)
        else:
            self._points.append((now, lines, lost))
        cutoff = now - self.window_s - 5.0
        while len(self._points) > 2 and self._points[0][0] < cutoff:
            self._points.popleft()

    def _window(self, now):
        """(span_s, d_received, d_lost) over the window, or None
        if there isn't enough history to say anything."""
        pts = [p for p in self._points if p[0] <= now]
        if len(pts) < 2:
            return None
        start = pts[0]
        for p in pts:
            if now - p[0] <= self.window_s:
                start = p
                break
        end = pts[-1]
        span = end[0] - start[0]
        if span <= 0:
            return None
        return span, end[1] - start[1], end[2] - start[2]

    def rate(self, now):
        """Datagrams received per second over the window."""
        win = self._window(now)
        if win is None:
            return None
        span, received, _lost = win
        return received / span

    def loss_pct(self, now):
        """Lost as a percentage of sent (received + lost)."""
        win = self._window(now)
        if win is None:
            return None
        _span, received, lost = win
        sent = received + lost
        if sent <= 0:
            return 0.0
        return 100.0 * lost / sent

    def quality(self, now, silent=False):
        """The one-word read. `silent` is the caller's knowledge
        that no packet has arrived past the disconnect threshold --
        a silent stream has no health to grade."""
        if silent:
            return SILENT
        win = self._window(now)
        if win is None or win[0] < MIN_SPAN_S:
            return WARMING
        pct = self.loss_pct(now)
        if pct is None:
            return WARMING
        if pct >= BAD_AT:
            return BAD
        if pct >= ROUGH_AT:
            return ROUGH
        return GOOD

    def summary(self, now, silent=False):
        """One short string for the detail line, e.g.
        'stream good -- 4.0/s, 0.4% lost'."""
        q = self.quality(now, silent=silent)
        if q == SILENT:
            return "stream silent"
        if q == WARMING:
            return "stream warming up"
        rate = self.rate(now)
        pct = self.loss_pct(now)
        return "stream %s -- %.1f/s, %.1f%% lost" % (
            q, rate if rate is not None else 0.0,
            pct if pct is not None else 0.0)
