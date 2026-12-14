"""THE WITNESS -- hover tooltips for the controls Nate actually sees.

WHY this module exists: the window is full of buttons, toggles and
banners whose names were written by the people who built the ports.
Nate should not have to memorise what any of them mean, or guess
what happens if he clicks one. A short hover note, in plain words,
turns every control into something self-explaining -- the way a
big, well-made program treats a first-time reader.

Design rules, on purpose:

  * One or two short sentences per control. A tooltip is a nudge,
    not a manual; the Help window (whelp) carries the long version.
  * No jargon without its explanation riding along. If a word like
    "port" or "datagram" has to appear, the sentence says what it
    does in ordinary life first.
  * A tooltip must never break the app. Hover help is decoration:
    if the widget has already been destroyed, if Tk is mid-teardown,
    or if anything at all goes wrong while showing or hiding, the
    tooltip quietly gives up instead of raising. Losing a tooltip
    is nothing; losing a live capture to a tooltip bug would be
    unforgivable.
  * Colours come from wtheme when that module is present, so the
    tooltip follows the app theme if the theme is ever split out
    of wui. Until then (and on any copy missing it) the fallbacks
    below match wui's dark surfaces, so the note still looks like
    it belongs to this window.
  * Importing this module creates no Tk root and opens no window,
    so headless checks and the self-test can import it freely.
    Tkinter itself is imported (that is safe); nothing is built
    until a Tooltip is attached to a live widget.
"""

import tkinter as tk

# -- colours ---------------------------------------------------------
# Pulled from wtheme if it can be imported, else the Witness's own
# dark palette (the same values wui paints with). Each attribute is
# looked up by the names a theme module would plausibly use, in
# order, so a partial theme still helps and a missing one costs
# nothing.
try:
    import wtheme as _theme
except Exception:               # no theme module yet -- that is
    _theme = None               # the normal case today, not an error


def _theme_colour(*names, **kwargs):
    fallback = kwargs["fallback"]
    if _theme is not None:
        for name in names:
            value = getattr(_theme, name, None)
            if isinstance(value, str) and value:
                return value
    return fallback


TIP_BG = _theme_colour("TOOLTIP_BG", "SURFACE2", "SURFACE",
                       fallback="#26252C")
TIP_FG = _theme_colour("TOOLTIP_FG", "INK", "FEED_FG",
                       fallback="#F5EEE4")
TIP_BORDER = _theme_colour("TOOLTIP_BORDER", "BORDER", "ACCENT",
                           fallback="#FFD02E")

# A readable size for a reader who did not ask to squint: never
# below the 9pt floor the brief sets, 10pt in practice.
TIP_FONT = ("TkDefaultFont", 10)
TIP_WRAP = 320                  # px: short lines, no wide ribbons
TIP_DELAY_DEFAULT = 600         # ms: long enough that sweeping the
                                # mouse across the window does not
                                # flash notes at every control passed


class Tooltip(object):
    """A small hover note attached to one widget.

    Shows after ``delay_ms`` of hovering, and hides the moment the
    pointer leaves, the widget is clicked, or the widget goes away.
    Clicking hides it on purpose: once Nate has acted on a control,
    a note floating over the result would only get in the way.
    """

    def __init__(self, widget, text, delay_ms=TIP_DELAY_DEFAULT):
        self.widget = widget
        self.text = text or ""
        self.delay_ms = int(delay_ms)
        self._after_id = None   # pending "show soon" timer, if any
        self._tip = None        # the Toplevel while it is visible
        # "+" keeps any binding the widget already had (buttons keep
        # their click behaviour, entries keep theirs): the tooltip
        # listens alongside the control, never instead of it.
        try:
            widget.bind("<Enter>", self._on_enter, add="+")
            widget.bind("<Leave>", self._on_leave, add="+")
            widget.bind("<ButtonPress>", self._on_press, add="+")
            # If the widget dies first (a tab rebuilt, a window
            # closed), drop the note with it instead of leaving a
            # floating window pointing at nothing.
            widget.bind("<Destroy>", self._on_destroy, add="+")
        except tk.TclError:
            # The widget was already gone when we tried to attach.
            # A missing tooltip is fine; a crash here is not.
            pass

    # -- events ------------------------------------------------------

    def _on_enter(self, _event=None):
        self._schedule()

    def _on_leave(self, _event=None):
        self.hide()

    def _on_press(self, _event=None):
        self.hide()

    def _on_destroy(self, _event=None):
        # The widget is going away mid-teardown: cancel the timer
        # without touching Tk calls that may already be invalid,
        # and forget the window -- Tk destroys children itself.
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        self._tip = None

    # -- show / hide ---------------------------------------------------

    def _schedule(self):
        self._cancel_timer()
        if not self.text:
            return
        try:
            self._after_id = self.widget.after(self.delay_ms,
                                               self._show)
        except tk.TclError:
            self._after_id = None

    def _cancel_timer(self):
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _show(self):
        self._after_id = None
        if self._tip is not None or not self.text:
            return
        try:
            if not self.widget.winfo_exists():
                return
        except tk.TclError:
            return
        try:
            tip = tk.Toplevel(self.widget)
            tip.wm_overrideredirect(True)
            # A thin border in the theme colour: the Toplevel itself
            # is the border, the label sits inside it with padding.
            tip.configure(background=TIP_BORDER)
            label = tk.Label(
                tip, text=self.text, background=TIP_BG,
                foreground=TIP_FG, font=TIP_FONT, justify="left",
                wraplength=TIP_WRAP, padx=8, pady=5)
            label.pack(padx=1, pady=1)
            # Just below the control, aligned to its left edge: the
            # eye is already there, so the note lands where Nate is
            # looking instead of following the pointer around.
            x = self.widget.winfo_rootx()
            y = (self.widget.winfo_rooty()
                 + self.widget.winfo_height() + 4)
            tip.wm_geometry("+%d+%d" % (x, y))
            self._tip = tip
        except tk.TclError:
            # The widget died between the timer firing and the
            # window being built. Nothing to show, nothing to fix.
            self._tip = None

    def hide(self):
        """Hide the note now. Safe to call at any time, any number
        of times, including after the widget has been destroyed."""
        self._cancel_timer()
        tip, self._tip = self._tip, None
        if tip is not None:
            try:
                tip.destroy()
            except tk.TclError:
                pass

    # Familiar alias: callers that think in show/destroy pairs get
    # the same never-crash behaviour under either name.
    destroy = hide


def attach(widget, text):
    """Attach a tooltip to ``widget`` and return the Tooltip.

    ``text`` may be the words to show, or the name of a REGISTRY
    entry (for example ``attach(btn, "packet_btn")``) -- the
    registry lookup is why integration can wire controls by name
    without copying the wording into wui. An unknown name is used
    as literal text, so a hand-written one-off note still works.
    """
    return Tooltip(widget, REGISTRY.get(text, text))


def tip(name):
    """The tooltip text for a logical control name, or "" if the
    name is unknown. Returning "" (not raising) lets callers wire
    a control conditionally: no entry, no tooltip, no fuss."""
    return REGISTRY.get(name, "")


# -- the wording -----------------------------------------------------
# One entry per logical control, keyed by the name integration uses
# when wiring it. Written for Nate: what the control does, and --
# where a click changes something -- what happens when he uses it.
REGISTRY = {
    "start_stop": (
        "Starts or stops listening for your consoles. Leave it "
        "listening before you launch a game -- that is the normal "
        "way to use The Witness."),
    "port": (
        "The UDP port number The Witness listens on -- think of it "
        "as the door number consoles knock on. Leave it at 39731 "
        "unless a build tells you otherwise."),
    "bind": (
        "Which network address The Witness listens on. Left blank "
        "it listens on all of them, which is what you want at home."),
    "captures_folder": (
        "Where captures, screenshots and Ghost Packets are saved. "
        "Click to pick a different folder if this one gets full or "
        "you want everything somewhere tidier."),
    "sound_cues": (
        "The short sounds for what happened: a falling tone for a "
        "crash, a low blip when a console disconnects, a soft tick "
        "when it recovers. Untick for silence."),
    "beep_on_park": (
        "Beeps when a console locks up or crashes, so you hear it "
        "from across the room. It only sounds at that moment, not "
        "the whole time."),
    "flash_on_park": (
        "Flashes and raises this window when a console locks up or "
        "crashes, so you notice even with the sound off. It calms "
        "back down again on its own."),
    "tray_icon": (
        "The little Witness icon down by the Windows clock. Its "
        "colour is the state: green is working, red is crashed, "
        "grey is disconnected -- a glance is a status check."),
    "start_minimized": (
        "Opens The Witness tucked away in the tray instead of as a "
        "big window. It is still listening either way -- it is "
        "meant to just always be there."),
    "feed_toggle": (
        "Shows or hides the raw feed: every line the console sends, "
        "exactly as it sent it. The plain-English panel above it is "
        "the friendly version of the same lines."),
    "plain_toggle": (
        "Shows or hides the What's happening panel: one plain "
        "sentence about what the game is doing right now, plus a "
        "short list of recent events in the same plain words."),
    "verdict_works": (
        "Your call: this run worked. Tap it while you still "
        "remember -- your verdict is saved with the run and rides "
        "into every summary and Ghost Packet."),
    "verdict_locked": (
        "Your call: the game locked up -- frozen, stuck, or stopped "
        "answering. This tells Ghost it was a hang, even if the "
        "banner never got to say CRASHED."),
    "verdict_crashed": (
        "Your call: the game crashed. Tap this if it died, closed, "
        "or threw you out -- your eyes outrank anything the app "
        "guessed from the stream."),
    "verdict_note": (
        "A short note in your own words about this run -- what you "
        "were doing when it happened. It is saved with your verdict "
        "and included in the Ghost Packet."),
    "summary_btn": (
        "Copies a short summary of this run to the clipboard: game, "
        "build, how long, how it ended, and your verdict. Handy to "
        "paste into chat for a quick report."),
    "digest_btn": (
        "Opens the digest: the fuller written report for this run, "
        "with the timeline of loads, stalls and the frozen spot. "
        "Good for reading; the Ghost Packet is the one to send."),
    "packet_btn": (
        "Makes the Ghost Packet: one zip file with the capture, the "
        "digest, the summary, your verdict and the screenshots. "
        "This is the file to send Ghost after a test."),
    "frame_filmstrip": (
        "The screenshots this run sent, newest last. The one with "
        "the red border is the picture on screen when it crashed -- "
        "it is pinned and never overwritten. Click any picture to "
        "save a copy."),
    "vid_mode": (
        "Stills sends a picture every few seconds, Live asks the "
        "console for a moving view of its top screen, and Off turns "
        "pictures off. The log lines keep flowing in every mode."),
    "record_btn": (
        "Records the live-view pictures into this run's folder, so "
        "you can watch the run back later from SESSIONS. Recordings "
        "are included when you make a Ghost Packet."),
    "search_box": (
        "Searches your saved sessions by game, build, date, outcome "
        "and verdict -- the details on the outside of each run. For "
        "words inside the logs themselves, use Search lines."),
    "search_lines_btn": (
        "Searches inside the capture text itself -- every line the "
        "console sent. Good for finding a place name, a state word, "
        "or the exact moment something was mentioned."),
    "library_open": (
        "Reopens the selected session on its timeline: where it "
        "loaded, where it stalled, and what the lines around each "
        "stall say. Double-clicking a session does the same thing."),
    "library_compare": (
        "Compares exactly two selected sessions side by side: did "
        "the new build stall at the same place as the old one? "
        "Select two rows first, then click this."),
    "builds_compare": (
        "Compares exactly two runs from the BUILDS list, overlaid "
        "on one timeline. Select the two run rows (the dated ones) "
        "first, then click this."),
    "timeline_scrub": (
        "Drag or click along this timeline to move through the run. "
        "Red marks are stalls, amber marks are spots where some "
        "messages were lost on the Wi-Fi."),
    "disk_warning": (
        "Your captures drive is nearly out of space, so a capture "
        "could fail mid-run. Free some space, or point Captures "
        "folder somewhere with more room."),
    "capture_state": (
        "The 3DS CAPTURE state: green means pictures are arriving, "
        "blue means it is looking for or connecting to your 3DS, "
        "amber means the pictures stopped, grey means not connected."),
    "capture_find": (
        "Looks for your 3DS on your Wi-Fi, trying the last one that "
        "worked first. Start the 3DS Capture module on the console "
        "before you click this."),
    "capture_ip": (
        "Your 3DS's address on the Wi-Fi, like 192.168.1.50 -- the "
        "3DS Capture launcher shows it. It is filled in for you "
        "after the first time it works."),
    "capture_connect": (
        "Connects straight to the address in the box, skipping the "
        "search. Use it when Find my 3DS can't see the console."),
    "capture_disconnect": (
        "Lets go of the console and stops showing its pictures. "
        "Click Find my 3DS (or Connect) to start again."),
    "capture_screenshot": (
        "Saves what is on both 3DS screens right now as PNG pictures "
        "in the recordings folder."),
    "capture_record": (
        "Starts recording both screens to video files (.avi) in the "
        "recordings folder. Click again to stop and save."),
    "capture_folder": (
        "Opens the folder where screenshots and recordings are saved."),
    "capture_log": (
        "Reads the capture.log from the 3DS's SD card "
        "(3ds-capture/capture.log) and explains it in plain words."),
    "capture_obs": (
        "Shares the 3DS pictures on this PC only, so OBS can show "
        "them: add a Browser Source with "
        "http://127.0.0.1:8090/obs/top (or /obs/bottom)."),
    "state_banner": (
        "The big state word for this console: WORKING, LOADING, "
        "WITNESS STALE, CRASHED or DISCONNECTED. Under it are the "
        "session clock, how long it has been in this state, and "
        "how healthy the stream looks."),
}
