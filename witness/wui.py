"""THE WITNESS -- Tkinter UI (live view + library + builds + tray).

Tkinter is imported here only, so the other modules stay headless.
Layout:

  header    port, Start/Stop, alert toggles, sound-cue toggle,
            disk-space guard, captures folder
  notebook  LIVE (status wall + per-tag tabs: banner, session
            clock, stream health, verdict taps, evidence buttons,
            screenshot filmstrip with the pinned park frame, feed),
            SESSIONS (the library: browse / metadata + full-text
            search / reopen on a timeline / digest / ghost packet),
            BUILDS (per game -> build -> run history, with a
            two-session compare overlay)
  timeline  a separate window per reopened session: dwell-over-
            time graph with park episodes and datagram gaps, the
            episode list, transition-ring lines, saved frames

The Witness is infrastructure, not an event: listening starts
with the app, it can start minimized, and its tray icon (Windows,
wtray) -- or, where no tray exists, the window/taskbar icon --
carries the worst live state's colour, so a glance at the taskbar
is a status check.

Crash alert: when a tag transitions into CRASHED (packets still
arriving, every engine counter frozen), the window lifts and
flashes and the sound cues fire -- Nate learns about a crash from
across the room. The scream belongs to that moment only: the
banner itself is small, and once the packets stop the tag stands
down to a grey DISCONNECTED with a "last seen" note, a digest is
written beside the capture, and the session files itself into
the library.

Builds with the W31LIVE heartbeat (Sam B33+) get two more reads,
both quiet: LOADING (steel blue -- the stamp path is frozen but
the heartbeat is watching a load climb; a sub-state of WORKING
that never alerts) and WITNESS STALE (amber -- the heartbeat's
raw counters move where the stamps are blind, so the banner
blames the witness, not the game).
"""

import base64
import datetime
import os
import queue
import shutil
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import wcore
import wevidence
import wframes
import whealth
import whistory
import wmaint
import wphases
import wplain
import wsearch
import wsessions
import wsettings
import wsound
import wtheme
import wvideo

try:
    import wdigest
    import wpacket
except ImportError:            # digest/packet are additive; the
    wdigest = None             # app must still run without them
    wpacket = None

try:
    import wtray
except ImportError:
    wtray = None

try:
    import wtooltip
    import whelp
except ImportError:            # tooltips + help are additive
    wtooltip = None            # polish; the app runs without them
    whelp = None

try:
    import wdialogs
except ImportError:            # friendly dialogs are additive too
    wdialogs = None

try:
    import wcapturetab         # the 3DS CAPTURE screen (additive too)
except ImportError:
    wcapturetab = None

# -- theme -----------------------------------------------------------
# The design system lives in wtheme (v4): tokens for a dark and a
# light palette, a typography scale, and the ttk styling, all
# contrast-checked there. The Witness serves every port, so its
# accent is the programme gold, not any single game's colour.
# The constants below mirror the ACTIVE palette because the
# per-tag widgets are plain tk (not ttk) and read these names at
# creation time; _set_palette() rebinds them from the settings
# before the app is built. State colours mean the same in both
# palettes -- a state's colour is a fact about the game, not
# window decoration -- and every state also carries a glyph
# (STATE_GLYPH), so colour is never the only signal.
APP_VERSION = "4.1"

BG = "#100F12"
SURFACE = "#1B1A1F"
SURFACE2 = "#26252C"
INK = "#F5EEE4"
DIM = "#A89F96"
ACCENT = "#FFD02E"
FEED_BG = "#0A0A0C"
FEED_FG = "#E8E2D8"
SEL_BG = "#3A3320"          # dark gold tint, for selections
BORDER = "#33322E"

STATE_STYLE = {}
STATE_GLYPH = {}

_PALETTE = wtheme.DARK
_TEXT_SCALE = 1.0
_FONTS = wtheme.fonts(1.0)
_TEXT_SIZE_SCALES = {"normal": 1.0, "large": 1.2, "largest": 1.4}


def _set_palette(theme_name, text_size="normal"):
    """Rebind the module colour/font globals from a wtheme
    palette + text size. Called from run() before the window is
    built, and again when the Settings tab saves a new theme --
    ttk styles follow at once; already-built tk widgets keep
    their creation colours until the next start (the Settings
    tab says so, in those words)."""
    global _PALETTE, _TEXT_SCALE, _FONTS
    _PALETTE = wtheme.get_palette(theme_name)
    _TEXT_SCALE = _TEXT_SIZE_SCALES.get(text_size, 1.0)
    _FONTS = wtheme.fonts(_TEXT_SCALE)
    states = _PALETTE["states"]
    globals().update({
        "BG": _PALETTE["bg"], "SURFACE": _PALETTE["surface"],
        "SURFACE2": _PALETTE["surface2"], "INK": _PALETTE["ink"],
        "DIM": _PALETTE["dim"], "ACCENT": _PALETTE["accent"],
        "FEED_BG": _PALETTE["feed_bg"],
        "FEED_FG": _PALETTE["feed_fg"],
        "SEL_BG": _PALETTE["sel_bg"], "BORDER": _PALETTE["border"],
        "STATE_STYLE": {s: (v[0], v[1]) for s, v in states.items()},
        "STATE_GLYPH": {s: v[2] for s, v in states.items()},
    })


_set_palette("dark")

# worst-state colour for the tray / window icon (wtray state names).
# LOADING rides WORKING's green (it is a sub-state of WORKING for
# alert purposes); STALE takes the amber WARN.
_ICON_STATE = {
    wcore.CRASHED: "CRASHED",
    wcore.STALE: "WARN",
    wcore.WORKING: "WORKING",
    wcore.LOADING: "WORKING",
    wcore.DISCONNECTED: "DISCONNECTED",
    wcore.IDLE: "DISCONNECTED",
}

# how alarming a state is, for the worst-state icon: a crash
# outranks a blind witness, which outranks healthy work.
_STATE_RANK = {
    wcore.CRASHED: 4,
    wcore.STALE: 3,
    wcore.WORKING: 2,
    wcore.LOADING: 2,
    wcore.DISCONNECTED: 1,
    wcore.IDLE: 1,
}

FEED_MAX_LINES = 2000
PLAIN_MAX_LINES = 300       # the plain feed is a narration, not
                            # a log: the last few hundred events
FEED_FLUSH_MS = 120         # feed appends are batched on this cadence
FILMSTRIP_MAX = 8           # recent frames kept per tag (+ the pin)


def apply_theme(root):
    """Apply the active palette through wtheme (clam-based ttk
    styling, contrast-checked tokens), plus DPI awareness so the
    window stays sharp on a scaled Windows display."""
    try:
        wtheme.enable_dpi_awareness(root)
    except Exception:
        pass
    return wtheme.apply_theme(root, _PALETTE, _TEXT_SCALE)


def set_window_icon(root):
    """The Witness mark: .ico on Windows (taskbar + title bar),
    logo.png via iconphoto everywhere else. Best-effort only."""
    app_dir = os.path.dirname(os.path.abspath(__file__))
    if os.name == "nt":
        try:
            root.iconbitmap(os.path.join(app_dir, "witness.ico"))
        except tk.TclError:
            pass
    png = os.path.join(app_dir, "logo.png")
    if os.path.exists(png):
        try:
            img = tk.PhotoImage(file=png)
            root.iconphoto(True, img)
            root._witness_icon = img      # keep the image alive
        except tk.TclError:
            pass


def _esc_bind(win):
    """Esc closes a pop-up window -- the shortcut the Help tab
    documents, wired the same way in every pop-up."""
    win.bind("<Escape>", lambda _e: win.destroy())


def _attach_tip(widget, name):
    """Module-level tooltip attach for the pop-up windows (the
    WitnessApp._tip method covers the main window)."""
    if wtooltip is None:
        return
    try:
        wtooltip.attach(widget, name)
    except Exception:
        pass


def _fmt_clock(seconds):
    """Session clocks: '07:12' under an hour, '1:02:33' over it."""
    if seconds is None:
        return "--:--"
    seconds = max(0, int(seconds))
    if seconds < 3600:
        return "%02d:%02d" % (seconds // 60, seconds % 60)
    return "%d:%02d:%02d" % (seconds // 3600, (seconds % 3600) // 60,
                             seconds % 60)


class WitnessApp(object):
    def __init__(self, root, settings):
        self.root = root
        self.settings = settings
        wsound.enabled = bool(settings.get("sound_cues", True))
        wsound.volume = settings.get("sound_volume", "medium")
        # index self-repair before anything reads the library:
        # a corrupt cache is quarantined and rebuilt, never trusted
        try:
            repaired, _n = wmaint.repair_index(settings["outdir"])
            self._index_note = ("index was corrupt -- rebuilt"
                                if repaired else "")
        except Exception:
            self._index_note = ""
        self.core = wcore.WitnessCore(
            outdir=settings["outdir"], bind=settings["bind"],
            port=int(settings["port"]))
        self.fonts = _FONTS         # for the 3DS CAPTURE screen
        self.palette = _PALETTE
        self.wdialogs = wdialogs
        self.capture = None         # wcapturetab.CaptureTab
        self.tabs = {}
        self.chip_labels = {}
        self._alerted = set()       # tags currently known CRASHED
        self._pending = {}          # tag -> [(text, kind)] feed backlog
        self._plain = {}            # tag -> wplain.PlainTranslator
        self._pending_plain = {}    # tag -> [str] plain-feed backlog
        self._panel_cache = {}      # tag -> last painted panel state
        self.library = None
        self._reset_stores()
        self._tag_first_rx = {}     # tag -> monotonic of first line
        self._tag_state = {}        # tag -> (display_state, since)
        self._health = {}           # tag -> whealth.HealthTracker
        self._health_last = {}      # tag -> last health feed time
        self._digested = set()      # (tag, capture path, lines)
        self._film = {}             # tag -> [(path, is_pin)]
        self._tray = None
        self._icon_state = None     # worst state currently iconified
        self._state_icons = {}      # wtray state -> PhotoImage
        self._disk_tick = 0
        self._beacon_note = ""      # beacon send failure, when the
                                    # core reports one (wcore
                                    # beacon_error / beacon_recovered)
        self._build()
        self._start_tray()
        self.core.start()
        self._set_status()
        self._check_disk()
        self._poll()
        self.root.after(FEED_FLUSH_MS, self._flush_feeds)
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        if self.settings.get("start_minimized"):
            root.iconify()

    def _reset_stores(self):
        """Per-captures-folder stores (verdicts, frames)."""
        self.verdicts = wevidence.VerdictStore(self.settings["outdir"])
        self.frame_store = wframes.FrameStore(self.settings["outdir"])

    # -- construction ------------------------------------------------

    def _build(self):
        root = self.root
        root.title("THE WITNESS %s -- New 3DS live log" % APP_VERSION)
        root.minsize(940, 620)
        try:
            root.geometry(self.settings.get("geometry") or "1080x720")
        except tk.TclError:
            root.geometry("1080x720")

        hdr = ttk.Frame(root, padding=6)
        hdr.pack(fill="x")
        self._brand_img = None
        logo_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "logo.png")
        if os.path.exists(logo_path):
            try:
                self._brand_img = tk.PhotoImage(
                    file=logo_path).subsample(9, 9)
                tk.Label(hdr, image=self._brand_img, bg=BG).pack(
                    side="left", padx=(2, 6))
            except tk.TclError:
                self._brand_img = None
        ttk.Label(hdr, text="THE WITNESS", style="Brand.TLabel").pack(
            side="left", padx=(0, 4))
        ttk.Label(hdr, text="v%s" % APP_VERSION,
                  style="Dim.TLabel").pack(side="left", padx=(0, 12))
        ttk.Label(hdr, text="UDP port:").pack(side="left")
        self.port_var = tk.StringVar(value=str(self.settings["port"]))
        self.port_entry = ttk.Entry(hdr, textvariable=self.port_var,
                                    width=7)
        self.port_entry.pack(side="left", padx=4)
        self.toggle_btn = ttk.Button(hdr, text="Stop", width=8,
                                     command=self._on_toggle)
        self.toggle_btn.pack(side="left", padx=4)
        self.status_var = tk.StringVar(value="")
        ttk.Label(hdr, textvariable=self.status_var).pack(
            side="left", padx=10)
        self.beep_var = tk.BooleanVar(
            value=bool(self.settings["beep_on_park"]))
        self.flash_var = tk.BooleanVar(
            value=bool(self.settings["flash_on_park"]))
        self.sound_var = tk.BooleanVar(
            value=bool(self.settings.get("sound_cues", True)))
        self.beep_chk = ttk.Checkbutton(
            hdr, text="Beep on crash", variable=self.beep_var,
            command=self._save_settings)
        self.beep_chk.pack(side="left")
        self.flash_chk = ttk.Checkbutton(
            hdr, text="Flash on crash", variable=self.flash_var,
            command=self._save_settings)
        self.flash_chk.pack(side="left")
        self.sound_chk = ttk.Checkbutton(
            hdr, text="Sound cues", variable=self.sound_var,
            command=self._on_sound_toggle)
        self.sound_chk.pack(side="left")
        self.outdir_btn = ttk.Button(hdr, text="Captures folder...",
                                     command=self._choose_outdir)
        self.outdir_btn.pack(side="right")
        self.outdir_var = tk.StringVar(value=self.core.outdir)
        ttk.Label(hdr, textvariable=self.outdir_var).pack(
            side="right", padx=6)
        self.disk_var = tk.StringVar(value="")
        disk_lbl = tk.Label(root, textvariable=self.disk_var, bg=BG,
                            fg="#ff5a4d", font=_FONTS["base_bold"])
        disk_lbl.pack(fill="x", padx=8)
        self._tip(self.toggle_btn, "start_stop")
        self._tip(self.port_entry, "port")
        self._tip(self.beep_chk, "beep_on_park")
        self._tip(self.flash_chk, "flash_on_park")
        self._tip(self.sound_chk, "sound_cues")
        self._tip(self.outdir_btn, "captures_folder")
        self._tip(disk_lbl, "disk_warning")

        self.chips = tk.Frame(root, bg=BG)
        self.chips.pack(fill="x")

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True)
        self.live_notebook = ttk.Notebook(self.notebook)
        self.notebook.add(self.live_notebook, text="LIVE")
        self._live_placeholder = None
        self._show_live_placeholder()
        self._build_library_tab()
        self._build_builds_tab()
        self._build_capture_tab()
        self._build_settings_tab()
        self._build_help_tab()
        self._bind_shortcuts()

    def _tip(self, widget, name):
        """Attach a registered tooltip (wtooltip) when the polish
        modules are present; silently nothing when they are not."""
        if wtooltip is None:
            return
        try:
            wtooltip.attach(widget, name)
        except Exception:
            pass

    # -- live empty state ---------------------------------------------

    def _show_live_placeholder(self):
        """Before the first console checks in, the LIVE tab says
        what to do instead of showing a blank notebook: the app
        is infrastructure, and a new user should never have to
        guess whether it is working."""
        if self._live_placeholder is not None:
            return
        fr = ttk.Frame(self.live_notebook)
        inner = ttk.Frame(fr, padding=36)
        inner.pack(expand=True)
        ttk.Label(inner, text="○", font=_FONTS["title"]).pack()
        ttk.Label(inner, text="Waiting for your 3DS…",
                  style="Title.TLabel").pack(pady=(8, 6))
        ttk.Label(
            inner, style="Dim.TLabel", justify="center",
            wraplength=540,
            text="Start a game on the 3DS — any build that carries "
                 "The Witness — and make sure the console and this "
                 "PC are on the same Wi-Fi. The run appears here "
                 "on its own; there's nothing to press.").pack()
        self.live_notebook.add(fr, text="WAITING")
        self._live_placeholder = fr

    def _hide_live_placeholder(self):
        if self._live_placeholder is not None:
            try:
                self.live_notebook.forget(self._live_placeholder)
                self._live_placeholder.destroy()
            except tk.TclError:
                pass
            self._live_placeholder = None

    # -- keyboard shortcuts (the set the Help tab documents) ----------

    def _bind_shortcuts(self):
        root = self.root
        root.bind_all("<F5>", lambda _e: (self._refresh_library(),
                                          self._refresh_builds()))
        root.bind_all("<Control-f>", self._shortcut_search)
        root.bind_all("<Control-F>", self._shortcut_search)
        for i in range(6):
            root.bind_all("<Control-Key-%d>" % (i + 1),
                          lambda _e, i=i: self._select_tab(i))

    def _shortcut_search(self, _event=None):
        self._select_tab(1)          # SESSIONS
        if hasattr(self, "search_entry"):
            self.search_entry.focus_set()

    def _select_tab(self, index):
        try:
            self.notebook.select(index)
        except tk.TclError:
            pass

    # -- tray / window icon ------------------------------------------

    def _start_tray(self):
        """Tray presence where Windows allows it; the coloured
        window icon is the documented fallback everywhere else."""
        if wtray is not None:
            for state in ("WORKING", "CRASHED", "DISCONNECTED", "WARN"):
                try:
                    png = wtray.state_png_bytes(state, size=48)
                    self._state_icons[state] = tk.PhotoImage(
                        data=base64.b64encode(png))
                except Exception:
                    pass
        if not self.settings.get("tray_icon", True) or wtray is None:
            return
        try:
            tray = wtray.TrayIcon()
            started = False
            try:
                started = tray.start()
            except TypeError:
                started = tray.start(
                    icon_dir=os.path.dirname(
                        os.path.abspath(__file__)))
            if started:
                self._tray = tray
        except Exception:
            self._tray = None

    def _update_icon_state(self):
        """The worst live state, carried by the tray icon -- or,
        with no tray, by the window/taskbar icon itself."""
        worst = "DISCONNECTED"
        worst_rank = 0
        for st in list(self.core.tags.values()):
            disp = st.display_state(time.monotonic())
            rank = _STATE_RANK.get(disp, 1)
            if rank > worst_rank:
                worst_rank = rank
                worst = _ICON_STATE.get(disp, "DISCONNECTED")
        if worst == self._icon_state:
            return
        self._icon_state = worst
        tray_live = self._tray is not None and getattr(
            self._tray, "available", False)
        if tray_live:
            try:
                self._tray.set_state(worst)
            except Exception:
                pass
        elif worst in self._state_icons:
            try:
                self.root.iconphoto(True, self._state_icons[worst])
            except tk.TclError:
                pass

    # -- settings ------------------------------------------------------

    def _on_sound_toggle(self):
        wsound.enabled = bool(self.sound_var.get())
        self._save_settings()

    def _save_settings(self):
        self.settings["beep_on_park"] = bool(self.beep_var.get())
        self.settings["flash_on_park"] = bool(self.flash_var.get())
        self.settings["sound_cues"] = bool(self.sound_var.get())
        try:
            self.settings["port"] = int(self.port_var.get())
        except ValueError:
            pass
        self.settings["outdir"] = self.core.outdir
        self.settings["bind"] = self.core.bind
        wsettings.save(self.settings)

    def _choose_outdir(self):
        chosen = filedialog.askdirectory(
            title="Captures folder", initialdir=self.core.outdir)
        if not chosen:
            return
        self._set_outdir(chosen)

    def _set_outdir(self, chosen):
        was_running = self.core.running
        self.core.close()
        self.core = wcore.WitnessCore(
            outdir=chosen, bind=self.settings["bind"],
            port=int(self.port_var.get()
                     if self.port_var.get().isdigit() else 39731))
        self.outdir_var.set(chosen)
        self.tabs = {}
        self.chip_labels = {}
        self._panel_cache = {}
        self._tag_first_rx = {}
        self._tag_state = {}
        self._health = {}
        self._health_last = {}
        self._digested = set()
        self._film = {}
        self.settings["outdir"] = chosen
        self._reset_stores()
        if self.capture is not None:
            self.capture.ctl.set_outdir(chosen)
        for child in self.live_notebook.winfo_children():
            child.destroy()
        for child in self.chips.winfo_children():
            child.destroy()
        self._live_placeholder = None
        self._show_live_placeholder()
        if was_running:
            self.core.start()
        self._save_settings()
        self._set_status()
        self._check_disk()
        self._refresh_library()
        self._refresh_builds()

    # -- transport -----------------------------------------------------

    def _set_status(self):
        if self.core.running:
            self.status_var.set(
                "Listening on UDP %d -- launch the game now.%s%s"
                % (self.core.port,
                   (" " + self._index_note) if self._index_note else "",
                   ("  " + self._beacon_note)
                   if self._beacon_note else ""))
            self.toggle_btn.config(text="Stop")
        else:
            self.status_var.set("Stopped.")
            self.toggle_btn.config(text="Start")

    def _on_toggle(self):
        if self.core.running:
            self.core.stop()
        else:
            try:
                self.core.port = int(self.port_var.get())
            except ValueError:
                pass
            self.core.start()
            self._save_settings()
        self._set_status()

    def _check_disk(self):
        try:
            _level, msg = wmaint.disk_guard(self.core.outdir)
        except Exception:
            msg = ""
        self.disk_var.set(msg)

    def _on_close(self):
        try:
            self.settings["geometry"] = self.root.geometry()
        except tk.TclError:
            pass
        self._save_settings()
        if self._tray is not None:
            try:
                self._tray.stop()
            except Exception:
                pass
        if self.capture is not None:
            try:
                self.capture.close()
            except Exception:
                pass
        self.core.close()
        self.root.destroy()

    # -- per-tag live tabs ------------------------------------------------

    def _make_tab(self, tag):
        self._hide_live_placeholder()
        frame = ttk.Frame(self.live_notebook)
        self.live_notebook.add(frame, text=tag)
        state_lbl = tk.Label(frame, text=wcore.IDLE,
                             font=_FONTS["state_word"])
        state_lbl.pack(fill="x", pady=(2, 0))
        self._tip(state_lbl, "state_banner")
        clock_var = tk.StringVar(value="")
        ttk.Label(frame, textvariable=clock_var, style="Dim.TLabel",
                  font=_FONTS["base_bold"]).pack(
                      fill="x", padx=8, pady=(2, 0))
        detail_var = tk.StringVar(value="")
        detail_lbl = ttk.Label(frame, textvariable=detail_var,
                               style="Dim.TLabel",
                               font=_FONTS["base"])
        detail_lbl.pack(fill="x", padx=8, pady=2)
        # what's happening: the plain-English layer (wplain) --
        # one live sentence plus its short event feed, translated
        # from the same lines the raw feed files. The raw feed
        # below stays one toggle away (the Feed checkbutton).
        plain_frame = ttk.Frame(frame)
        plain_frame.pack(fill="x", padx=8, pady=(4, 2))
        ttk.Label(plain_frame, text="WHAT'S HAPPENING",
                  style="Dim.TLabel",
                  font=_FONTS["small_bold"]).pack(
                      anchor="w")
        plain_var = tk.StringVar(value="Waiting for the console...")
        tk.Label(plain_frame, textvariable=plain_var, bg=BG,
                 fg=INK, font=_FONTS["plain_sentence_bold"],
                 anchor="w", justify="left",
                 wraplength=980).pack(fill="x", pady=(1, 2))
        plain_feed = tk.Text(plain_frame, wrap="word", height=5,
                             font=_FONTS["base"],
                             bg=SURFACE, fg=FEED_FG,
                             insertbackground=ACCENT,
                             selectbackground=SEL_BG, relief="flat",
                             borderwidth=0, highlightthickness=1,
                             highlightbackground=BORDER,
                             highlightcolor=ACCENT)
        plain_feed.pack(fill="x")
        if not self.settings.get("show_plain", True):
            plain_frame.pack_forget()
        # verdict taps: Nate's eyes are the verdict -- catch them
        # at the source, while he's still looking at the run
        vrow = ttk.Frame(frame)
        vrow.pack(fill="x", padx=8, pady=(2, 0))
        ttk.Label(vrow, text="Your verdict:").pack(side="left")
        vbtns = {}
        _vtip = {wevidence.WORKS: "verdict_works",
                 wevidence.LOCKED: "verdict_locked",
                 wevidence.CRASHED: "verdict_crashed"}
        for key, label in ((wevidence.WORKS, "Works"),
                           (wevidence.LOCKED, "Locked up"),
                           (wevidence.CRASHED, "Crashed")):
            btn = ttk.Button(
                vrow, text=label, width=11,
                command=lambda t=tag, k=key: self._tap_verdict(t, k))
            btn.pack(side="left", padx=3)
            self._tip(btn, _vtip[key])
            vbtns[key] = btn
        note_var = tk.StringVar()
        note_entry = ttk.Entry(vrow, textvariable=note_var, width=34)
        note_entry.pack(side="left", padx=6)
        self._tip(note_entry, "verdict_note")
        ttk.Button(vrow, text="Set note",
                   command=lambda t=tag: self._tap_note(t)).pack(
                       side="left")
        verdict_var = tk.StringVar(value="")
        ttk.Label(frame, textvariable=verdict_var, style="Dim.TLabel"
                  ).pack(fill="x", padx=8)
        # evidence buttons: the one-click routes out of a live run
        brow = ttk.Frame(frame)
        brow.pack(fill="x", padx=8, pady=(2, 2))
        _b = ttk.Button(brow, text="Copy summary",
                        command=lambda t=tag: self._live_summary(t))
        _b.pack(side="left", padx=3)
        self._tip(_b, "summary_btn")
        _b = ttk.Button(brow, text="Digest",
                        command=lambda t=tag: self._live_digest(t))
        _b.pack(side="left", padx=3)
        self._tip(_b, "digest_btn")
        _b = ttk.Button(brow, text="Ghost packet",
                        command=lambda t=tag: self._live_packet(t))
        _b.pack(side="left", padx=3)
        self._tip(_b, "packet_btn")
        self.feed_var = tk.BooleanVar(
            value=bool(self.settings.get("show_feed", True)))
        _chk = ttk.Checkbutton(brow, text="Feed",
                               variable=self.feed_var,
                               command=lambda t=tag:
                                   self._toggle_feed(t))
        _chk.pack(side="right")
        self._tip(_chk, "feed_toggle")
        self.plain_var = tk.BooleanVar(
            value=bool(self.settings.get("show_plain", True)))
        _chk = ttk.Checkbutton(brow, text="What's happening",
                               variable=self.plain_var,
                               command=lambda t=tag:
                                   self._toggle_plain(t))
        _chk.pack(side="right")
        self._tip(_chk, "plain_toggle")
        # live view (protocol v3): per-tag view mode + recording.
        # The mode buttons only ASK (W2MODE via the back-channel);
        # the console's own gates decide what it sends. REC writes
        # every displayed video frame into the session's frames
        # folder as a replayable sequence.
        vrow2 = ttk.Frame(frame)
        vrow2.pack(fill="x", padx=8, pady=(2, 0))
        ttk.Label(vrow2, text="View:").pack(side="left")
        vid_btns = {}
        for mode, label in (("stills", "Stills"), ("live", "Live"),
                            ("off", "Off")):
            btn = ttk.Button(
                vrow2, text=label, width=8,
                command=lambda t=tag, m=mode:
                    self._set_vid_mode(t, m))
            btn.pack(side="left", padx=2)
            self._tip(btn, "vid_mode")
            vid_btns[mode] = btn
        rec_btn = ttk.Button(
            vrow2, text="● Record", width=11,
            command=lambda t=tag: self._toggle_rec(t))
        rec_btn.pack(side="left", padx=(10, 2))
        self._tip(rec_btn, "record_btn")
        vid_var = tk.StringVar(value="")
        ttk.Label(vrow2, textvariable=vid_var, style="Dim.TLabel"
                  ).pack(side="left", padx=6)
        shot_info = tk.StringVar(
            value="Screenshot: no frame received yet")
        ttk.Label(frame, textvariable=shot_info,
                  style="Dim.TLabel").pack(anchor="w", padx=8)
        shot_lbl = tk.Label(frame, text="(no frame)", width=60, height=8,
                            bg=FEED_BG, fg=DIM)
        shot_lbl.pack(padx=6, pady=4)
        self._tip(shot_lbl, "frame_filmstrip")
        film = tk.Frame(frame, bg=BG)
        film.pack(fill="x", padx=6, pady=(0, 2))
        feed_frame = ttk.Frame(frame)
        feed_frame.pack(fill="both", expand=True, padx=6, pady=4)
        feed = tk.Text(feed_frame, wrap="word", height=12,
                       font=_FONTS["mono"], bg=FEED_BG, fg=FEED_FG,
                       insertbackground=ACCENT, selectbackground=SEL_BG,
                       relief="flat", borderwidth=0,
                       highlightthickness=1, highlightbackground=BORDER,
                       highlightcolor=ACCENT)
        scroll = ttk.Scrollbar(feed_frame, command=feed.yview)
        feed.config(yscrollcommand=scroll.set)
        feed.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        feed.tag_config("gap", foreground="#ff5a4d")
        if not self.feed_var.get():
            feed_frame.pack_forget()
        chip = tk.Label(self.chips, text=tag, padx=10, pady=3, bg=SURFACE,
                        fg=INK, font=_FONTS["base_bold"])
        chip.pack(side="left", padx=2, pady=2)
        self.chip_labels[tag] = chip
        self.tabs[tag] = {
            "state_lbl": state_lbl, "detail_var": detail_var,
            "clock_var": clock_var, "shot_info": shot_info,
            "plain_var": plain_var, "plain_feed": plain_feed,
            "plain_frame": plain_frame, "detail_lbl": detail_lbl,
            "shot_lbl": shot_lbl, "feed": feed,
            "feed_frame": feed_frame, "film": film,
            "photo": None, "thumb_refs": [],
            "vbtns": vbtns, "note_var": note_var,
            "verdict_var": verdict_var,
            "vid_btns": vid_btns, "rec_btn": rec_btn,
            "vid_var": vid_var, "vid_mode": "stills",
            "recorder": None,
        }
        self._refresh_verdict_row(tag)
        self._paint_vid_mode(tag)

    def _toggle_feed(self, tag):
        self.settings["show_feed"] = bool(self.feed_var.get())
        self._save_settings()
        for t in self.tabs.values():
            if self.feed_var.get():
                t["feed_frame"].pack(fill="both", expand=True,
                                     padx=6, pady=4)
            else:
                t["feed_frame"].pack_forget()

    def _toggle_plain(self, tag):
        self.settings["show_plain"] = bool(self.plain_var.get())
        self._save_settings()
        for t in self.tabs.values():
            if self.plain_var.get():
                # re-pack in place (under the detail line), not
                # at the bottom of the tab
                t["plain_frame"].pack(fill="x", padx=8, pady=(4, 2),
                                      after=t["detail_lbl"])
            else:
                t["plain_frame"].pack_forget()

    # -- verdicts (live) ---------------------------------------------------

    def _tag_capture(self, tag):
        return self.core.capture_path(tag)

    def _tap_verdict(self, tag, verdict):
        path = self._tag_capture(tag)
        if not path:
            return
        t = self.tabs[tag]
        self.verdicts.set(path, verdict,
                          note=t["note_var"].get().strip())
        self._refresh_verdict_row(tag)

    def _tap_note(self, tag):
        path = self._tag_capture(tag)
        if not path:
            return
        rec = self.verdicts.get(path)
        self.verdicts.set(path, rec["verdict"] if rec else None,
                          note=self.tabs[tag]["note_var"].get().strip())
        self._refresh_verdict_row(tag)

    def _refresh_verdict_row(self, tag):
        t = self.tabs.get(tag)
        if t is None:
            return
        path = self._tag_capture(tag)
        rec = self.verdicts.get(path) if path else None
        if rec and rec.get("verdict"):
            label = wevidence.VERDICT_LABELS.get(rec["verdict"],
                                                 rec["verdict"])
            note = (rec.get("note") or "").strip()
            t["verdict_var"].set("Your verdict: %s%s"
                                 % (label, (" -- " + note) if note
                                    else ""))
        elif path:
            t["verdict_var"].set("Your verdict: not set yet")
        else:
            t["verdict_var"].set("")

    # -- evidence (live) ---------------------------------------------------

    def _live_session(self, tag):
        """Parse the tag's capture as it stands -- digests and
        packets are computed from the file, never from live state,
        so what Nate sends is what the capture says."""
        path = self._tag_capture(tag)
        if not path or not os.path.exists(path):
            return None
        return wsessions.Session(path)

    def _live_summary(self, tag):
        st = self.core.tags.get(tag)
        if st is None:
            return
        sess = self._live_session(tag)
        if sess is not None:
            text = wevidence.summary_for_session(sess, self.verdicts)
        else:
            text = wevidence.format_summary(
                game=st.game, build=st.build, line_count=st.lines,
                lost_packets=st.lost_packets,
                gap_events=st.gap_events,
                verdict_rec=self.verdicts.get(self._tag_capture(tag)))
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status_var.set("Summary for %s copied to the clipboard."
                            % tag)

    def _live_digest(self, tag):
        sess = self._live_session(tag)
        if sess is None or wdigest is None:
            return
        TextWindow(self.root, "Digest -- %s" % tag,
                   wdigest.build_digest(sess, self.verdicts))

    def _live_packet(self, tag):
        sess = self._live_session(tag)
        if sess is None or wpacket is None:
            return
        stem = wframes.capture_stem(sess.path)
        frames_dir = self.frame_store.session_dir(stem)
        path = wpacket.make_ghost_packet(
            sess, self.verdicts,
            frames_dir=frames_dir if os.path.isdir(frames_dir)
            else None)
        self.status_var.set("Ghost packet written: %s" % path)

    # -- frames --------------------------------------------------------------

    def _show_frame(self, tag, fr):
        t = self.tabs.get(tag)
        if t is None:
            return
        path = self._tag_capture(tag)
        if path:
            stem = wframes.capture_stem(path)
            self.frame_store.save_frame(stem, fr)
            self._film_add(tag, stem)
        ppm = wcore.rgb565_to_ppm(fr.data, fr.w, fr.h) \
            if len(fr.data) == fr.w * fr.h * 2 else None
        if ppm is None:
            t["shot_info"].set(
                "Screenshot: frame %s arrived with a bad buffer "
                "(%d bytes for %dx%d) -- not shown"
                % (fr.frame_id, len(fr.data), fr.w, fr.h))
            return
        # raw PPM bytes, NOT base64: Tk's image layer accepts
        # the P6 magic directly, while the base64 pre-decode is
        # build-dependent and refuses on some Tk builds (found
        # by the v3 GUI smoke -- this call had never run with a
        # real frame before, because no frame ever arrived)
        img = tk.PhotoImage(data=ppm)
        if 100 <= fr.w < 400:
            img = img.zoom(max(1, 400 // fr.w))
        t["photo"] = img
        t["shot_lbl"].config(image=img, text="", width=0, height=0)
        t["shot_info"].set(
            "Screenshot: frame %s -- %dx%d %s -- received %s"
            % (fr.frame_id, fr.w, fr.h, fr.fmt,
               fr.rx_wall.strftime("%H:%M:%S")))

    # -- live view (protocol v3) --------------------------------------

    def _paint_vid_mode(self, tag):
        t = self.tabs.get(tag)
        if t is None:
            return
        for mode, btn in t["vid_btns"].items():
            label = {"stills": "Stills", "live": "Live",
                     "off": "Off"}[mode]
            btn.config(text=("● " + label) if mode == t["vid_mode"]
                       else label)

    def _set_vid_mode(self, tag, mode):
        t = self.tabs.get(tag)
        if t is None:
            return
        t["vid_mode"] = mode
        self._paint_vid_mode(tag)
        if mode != "live":
            self._stop_rec(tag)
        self.core.set_video_mode(tag, mode,
                                 rate=5 if mode == "live" else None)
        t["vid_var"].set(
            {"stills": "stills: a picture every few seconds, "
                       "full-res at a park",
             "live": "live view requested -- the console answers "
                     "if its build carries the video sender",
             "off": "pictures off (lines keep flowing)"}[mode])

    def _toggle_rec(self, tag):
        t = self.tabs.get(tag)
        if t is None:
            return
        if t["recorder"] is not None:
            self._stop_rec(tag)
            return
        path = self._tag_capture(tag)
        if not path:
            t["vid_var"].set("nothing to record yet -- no capture "
                             "for this tag")
            return
        stem = wframes.capture_stem(path)
        t["recorder"] = wvideo.VideoRecorder(
            self.frame_store.session_dir(stem))
        t["rec_btn"].config(text="■ Stop REC")
        t["vid_var"].set("RECORDING -- frames land in the "
                         "session's frames folder")

    def _stop_rec(self, tag):
        t = self.tabs.get(tag)
        if t is None or t.get("recorder") is None:
            return
        n = t["recorder"].count
        t["recorder"] = None
        t["rec_btn"].config(text="● Record")
        t["vid_var"].set("recorded %d frame(s) -- reopen the "
                         "session and choose Watch" % n)

    def _show_video(self, tag, fr):
        t = self.tabs.get(tag)
        if t is None or t["vid_mode"] != "live":
            return          # video never displaces the stills
                            # pane unless live mode is chosen
        if t["recorder"] is not None:
            try:
                t["recorder"].write(fr)
            except (OSError, ValueError):
                self._stop_rec(tag)
        if len(fr.data) != fr.w * fr.h * 2:
            return
        ppm = wcore.rgb565_to_ppm(fr.data, fr.w, fr.h)
        img = tk.PhotoImage(data=ppm)   # raw, per _show_frame
        if fr.w < 400:
            img = img.zoom(max(1, 400 // fr.w))
        t["photo"] = img
        t["shot_lbl"].config(image=img, text="", width=0, height=0)
        t["shot_info"].set(
            "LIVE: frame %s -- %dx%d -- %s -- received %s"
            % (fr.frame_id, fr.w, fr.h,
               "complete" if fr.complete else "PARTIAL (tiles "
               "missing -- next frame repairs them)",
               fr.rx_wall.strftime("%H:%M:%S")))

    def _film_add(self, tag, stem):
        """Rebuild the tag's filmstrip: the pinned park frame
        first (it is never rotated away), then the newest saves."""
        t = self.tabs.get(tag)
        if t is None:
            return
        store = self.frame_store
        pins = store.pinned_for(stem)
        recent = [p for p in store.frames_for(stem)
                  if p not in pins][-FILMSTRIP_MAX:]
        entries = [(p, True) for p in pins] \
            + [(p, False) for p in recent]
        for child in t["film"].winfo_children():
            child.destroy()
        t["thumb_refs"] = []
        for path, is_pin in entries:
            try:
                img = tk.PhotoImage(file=path)
            except tk.TclError:
                continue
            # thumbnail: subsample down to ~54 px tall
            factor = max(1, img.height() // 54)
            if factor > 1:
                img = img.subsample(factor, factor)
            lbl = tk.Label(t["film"], image=img, bg=BG,
                           highlightthickness=2,
                           highlightbackground="#d42b2b" if is_pin
                           else BORDER)
            lbl.pack(side="left", padx=2)
            lbl.bind("<Button-1>",
                     lambda _e, p=path: self._save_frame_as(p))
            t["thumb_refs"].append(img)
        if pins:
            tk.Label(t["film"], text="red border = the park frame",
                     bg=BG, fg=DIM).pack(side="left", padx=6)

    def _save_frame_as(self, path):
        dest = filedialog.asksaveasfilename(
            title="Save frame as PNG",
            initialfile=os.path.basename(path),
            defaultextension=".png",
            filetypes=(("PNG image", "*.png"),))
        if dest:
            shutil.copyfile(path, dest)

    def _pin_latest_frame(self, tag):
        """On a crash: pin the frame on screen. It is the visual
        evidence for the freeze and must survive everything."""
        st = self.core.tags.get(tag)
        path = self._tag_capture(tag)
        if st is None or st.latest_frame is None or not path:
            return
        stem = wframes.capture_stem(path)
        pinned = self.frame_store.pin_frame(stem, st.latest_frame)
        if pinned:
            self._film_add(tag, stem)

    # -- feed ------------------------------------------------------------------

    def _queue_feed(self, tag, text, kind=None):
        """Buffer a feed line; the flush timer paints in batches so
        a burst of packets costs one text insert, not one per line."""
        self._pending.setdefault(tag, []).append((text, kind))

    def _queue_plain(self, tag, text):
        """Feed one raw line to the tag's plain-English
        translator and buffer whatever it makes of it. Lines it
        doesn't know simply produce nothing -- the raw feed
        already has them."""
        tr = self._plain.get(tag)
        if tr is None:
            game = tag.split("/", 1)[0].upper() if "/" in tag \
                else None
            tr = self._plain[tag] = wplain.PlainTranslator(
                game=game)
        for rel, plain_text in tr.feed_line(text):
            self._pending_plain.setdefault(tag, []).append(
                "[%s] %s" % (wplain.fmt_clock(rel), plain_text))

    def _flush_feeds(self):
        for tag in list(self._pending):
            items = self._pending.pop(tag)
            t = self.tabs.get(tag)
            if t is None:
                continue
            feed = t["feed"]
            at_bottom = feed.yview()[1] >= 0.999
            run_kind, run = None, []
            for text, kind in items:
                if kind != run_kind and run:
                    self._insert_run(feed, run, run_kind)
                    run = []
                run_kind = kind
                run.append(text)
            if run:
                self._insert_run(feed, run, run_kind)
            lines = int(feed.index("end-1c").split(".")[0])
            if lines > FEED_MAX_LINES:
                feed.delete("1.0", "%d.0" % (lines - FEED_MAX_LINES))
            if at_bottom:
                feed.see("end")
        for tag in list(self._pending_plain):
            items = self._pending_plain.pop(tag)
            t = self.tabs.get(tag)
            if t is None:
                continue
            feed = t["plain_feed"]
            at_bottom = feed.yview()[1] >= 0.999
            feed.insert("end", "\n".join(items) + "\n")
            lines = int(feed.index("end-1c").split(".")[0])
            if lines > PLAIN_MAX_LINES:
                feed.delete("1.0", "%d.0" % (lines - PLAIN_MAX_LINES))
            if at_bottom:
                feed.see("end")
        self.root.after(FEED_FLUSH_MS, self._flush_feeds)

    @staticmethod
    def _insert_run(feed, texts, kind):
        blob = "\n".join(texts) + "\n"
        if kind:
            feed.insert("end", blob, kind)
        else:
            feed.insert("end", blob)

    # -- crash alert -----------------------------------------------------

    def _crash_alert(self, tag, waypoint):
        if self.flash_var.get():
            try:
                self.root.lift()
                self.root.attributes("-topmost", True)
                self.root.after(1200, lambda: self.root.attributes(
                    "-topmost", False))
                self.root.focus_force()
            except tk.TclError:
                pass
        if self.beep_var.get():
            self.root.bell()
        wsound.cue_crashed()
        self._pin_latest_frame(tag)

    # -- session end: the digest writes itself ----------------------------

    def _on_session_end(self, tag):
        """A stream stood down: file its digest beside the capture
        (computed from the file, so it says what the capture says),
        and refresh the library so the run is already indexed."""
        self._stop_rec(tag)
        path = self._tag_capture(tag)
        if not path or wdigest is None:
            return
        st = self.core.tags.get(tag)
        key = (tag, path, st.lines if st else 0)
        if key in self._digested:
            return
        self._digested.add(key)

        def _write():
            sess = self._live_session(tag)
            if sess is not None:
                try:
                    wdigest.write_digest(sess, self.verdicts)
                except Exception:
                    pass
                # Settings -> Captures: file the Ghost Packet on
                # its own too, so the evidence bundle exists even
                # if nobody thinks to click for it
                if self.settings.get("packet_autosave") \
                        and wpacket is not None:
                    try:
                        stem = wframes.capture_stem(sess.path)
                        fdir = self.frame_store.session_dir(stem)
                        wpacket.make_ghost_packet(
                            sess, self.verdicts,
                            frames_dir=fdir if os.path.isdir(fdir)
                            else None)
                    except Exception:
                        pass
            self._refresh_library()
            self._refresh_builds()

        self.root.after(1500, _write)

    # -- event pump ------------------------------------------------------

    def _poll(self):
        pending_video = {}
        try:
            while True:
                ev = self.core.events.get_nowait()
                if ev[0] in ("tag", "line", "frame", "video"):
                    if ev[1] not in self.tabs:
                        self._make_tab(ev[1])
                    if ev[1] not in self._tag_first_rx:
                        self._tag_first_rx[ev[1]] = time.monotonic()
                if ev[0] == "line":
                    self._queue_feed(ev[1], ev[2])
                    self._queue_plain(ev[1], ev[2])
                elif ev[0] == "gap":
                    self._queue_feed(
                        ev[1],
                        "--- GAP: %d datagram(s) lost before this point "
                        "(console net counters) ---" % ev[2],
                        kind="gap")
                elif ev[0] == "frame":
                    self._show_frame(ev[1], ev[2])
                elif ev[0] == "video":
                    # last one wins per poll cycle: decoding every
                    # queued frame would let a fast stream starve
                    # the UI; the pane shows the newest picture
                    pending_video[ev[1]] = ev[2]
                elif ev[0] == "crashed":
                    self._crash_alert(ev[1], ev[2])
                elif ev[0] == "beacon_error":
                    # the discovery beacon is not sending: say so
                    # on the header status line instead of letting
                    # auto-discovery fail invisibly (B34 section
                    # 2.3). The core rate-limits these events, so
                    # this cannot flap.
                    self._beacon_note = "Beacon: %s" % ev[1]
                    self._set_status()
                elif ev[0] == "beacon_recovered":
                    self._beacon_note = ""
                    self._set_status()
        except queue.Empty:
            pass
        for tag, fr in pending_video.items():
            self._show_video(tag, fr)
        self.core.tick(time.monotonic())
        if self._tray is not None and self._tray.restore_requested \
                .is_set():
            self._tray.restore_requested.clear()
            try:
                self.root.deiconify()
                self.root.lift()
            except tk.TclError:
                pass
        self._refresh_panels()
        self._update_icon_state()
        self._disk_tick += 1
        if self._disk_tick >= 200:      # ~30 s at the poll cadence
            self._disk_tick = 0
            self._check_disk()
        self.root.after(150, self._poll)

    def _refresh_panels(self):
        """Repaint only what changed: this runs on the poll cadence,
        and reconfiguring every label every tick is what made the
        old UI feel sticky under a fast stream."""
        now = time.monotonic()
        # snapshot: the receiver thread can register a first-seen
        # tag at any moment, and iterating the live dict here
        # would race it ("dictionary changed size during
        # iteration" -- found by the v4 robustness pass)
        for tag, st in list(self.core.tags.items()):
            t = self.tabs.get(tag)
            if t is None:
                continue
            disp = st.display_state(now)
            # stream health, fed about once a second per tag
            if now - self._health_last.get(tag, 0.0) >= 1.0:
                self._health_last[tag] = now
                self._health.setdefault(
                    tag, whealth.HealthTracker()).note(
                        now, st.lines, st.lost_packets)
            # state transitions: sound cues + the end-of-session
            # digest. The banner math lives in _tag_state.
            prev = self._tag_state.get(tag)
            if prev is None or prev[0] != disp:
                if prev is not None:
                    if disp == wcore.DISCONNECTED \
                            and prev[0] in (wcore.WORKING,
                                            wcore.LOADING,
                                            wcore.STALE,
                                            wcore.CRASHED):
                        wsound.cue_disconnected()
                        self._on_session_end(tag)
                    elif prev[0] == wcore.CRASHED \
                            and disp in (wcore.WORKING,
                                         wcore.LOADING,
                                         wcore.STALE):
                        # the alarm stands down: heartbeat
                        # evidence (LOADING/STALE) counts as a
                        # recovery too -- the crash read was the
                        # witness's mistake, and the soft tick
                        # says so
                        wsound.cue_recovered()
                self._tag_state[tag] = (disp, now)
            bg, fg = STATE_STYLE[disp]
            headline = disp
            chip_headline = disp
            if disp == wcore.CRASHED:
                if st.crash_waypoint:
                    headline = "CRASHED @ %s" % st.crash_waypoint
                    chip_headline = headline
            elif disp == wcore.STALE:
                headline = "WITNESS STALE"
                chip_headline = headline
            elif disp == wcore.DISCONNECTED:
                headline = "DISCONNECTED — %s" % st.disconnect_note()
            # the state's glyph rides in front of the word, so the
            # banner never asks Nate to read colour alone
            glyph = STATE_GLYPH.get(disp, "")
            if glyph:
                headline = "%s  %s" % (glyph, headline)
                chip_headline = "%s  %s" % (glyph, chip_headline)
            age = st.last_packet_age(now)
            engdwell = wcore.as_int(st.fields.get("engdwell"))
            cur_wp = wcore.wp_name(st.fields.get("engwp"))
            parts = []
            if disp == wcore.LOADING:
                # the load speaks first, in its own words
                parts.append(st.load_note())
            elif disp == wcore.STALE:
                # say plainly whose failure this is: ours
                parts.append(st.stale_note())
            if cur_wp:
                parts.append("now: %s (%s)"
                             % (wphases.plain_waypoint(cur_wp), cur_wp))
            if engdwell is not None:
                parts.append("engine dwell %d ms" % engdwell)
            parts.append("last packet %s"
                         % ("--" if age is None else "%.0f s ago" % age))
            parts.append("%d lines" % st.lines)
            tracker = self._health.get(tag)
            if tracker is not None:
                parts.append(tracker.summary(
                    now, silent=(disp == wcore.DISCONNECTED)))
            if st.lost_packets:
                parts.append("%d datagrams lost in %d gap(s)"
                             % (st.lost_packets, st.gap_events))
            if st.frames_received or st.frames_dropped:
                parts.append("frames %d ok / %d dropped"
                             % (st.frames_received, st.frames_dropped))
            if st.vid_shown:
                parts.append("video %d shown (%d complete / "
                             "%d partial)"
                             % (st.vid_shown, st.vid_complete,
                                st.vid_partial))
            if st.chunks_expected_total:
                parts.append("chunks %d of %d arrived"
                             % (st.chunks_got_total,
                                st.chunks_expected_total))
            if st.last_frame_fail:
                parts.append(st.last_frame_fail)
            detail = "  |  ".join(parts)
            first_rx = self._tag_first_rx.get(tag)
            state_since = self._tag_state.get(tag, (disp, now))[1]
            clock = "Session %s  --  in this state %s" % (
                _fmt_clock(now - first_rx if first_rx else None),
                _fmt_clock(now - state_since))
            cache = self._panel_cache.setdefault(tag, {})
            if cache.get("panel") != (headline, bg, fg, detail, clock):
                cache["panel"] = (headline, bg, fg, detail, clock)
                t["state_lbl"].config(text=headline, bg=bg, fg=fg)
                t["detail_var"].set(detail)
                t["clock_var"].set(clock)
            chip = self.chip_labels.get(tag)
            chip_state = ("%s %s" % (tag, chip_headline), bg, fg)
            if chip is not None and cache.get("chip") != chip_state:
                cache["chip"] = chip_state
                chip.config(text=chip_state[0], bg=bg, fg=fg)
            # the plain sentence, repainted only when it changes
            tr = self._plain.get(tag)
            if tr is not None:
                tr.note_link(disp)
                sent = tr.sentence()
                if cache.get("plain") != sent:
                    cache["plain"] = sent
                    t["plain_var"].set(sent)

    # -- session library ---------------------------------------------------

    def _build_library_tab(self):
        frame = ttk.Frame(self.notebook)
        self.notebook.add(frame, text="SESSIONS")
        bar = ttk.Frame(frame, padding=6)
        bar.pack(fill="x")
        ttk.Label(bar, text="Search:").pack(side="left")
        self.search_var = tk.StringVar()
        entry = ttk.Entry(bar, textvariable=self.search_var, width=24)
        entry.pack(side="left", padx=4)
        entry.bind("<KeyRelease>", lambda _e: self._refresh_library())
        self.search_entry = entry
        self._tip(entry, "search_box")
        _b = ttk.Button(bar, text="Rescan",
                        command=self._refresh_library)
        _b.pack(side="left", padx=4)
        _b = ttk.Button(bar, text="Open timeline",
                        command=self._open_selected)
        _b.pack(side="left", padx=4)
        self._tip(_b, "library_open")
        ttk.Label(bar, text="In captures:").pack(side="left", padx=(14, 0))
        self.textsearch_var = tk.StringVar()
        ts_entry = ttk.Entry(bar, textvariable=self.textsearch_var,
                             width=24)
        ts_entry.pack(side="left", padx=4)
        ts_entry.bind("<Return>", lambda _e: self._search_in_captures())
        _b = ttk.Button(bar, text="Search lines",
                        command=self._search_in_captures)
        _b.pack(side="left")
        self._tip(_b, "search_lines_btn")
        brow = ttk.Frame(frame, padding=(6, 0))
        brow.pack(fill="x")
        _b = ttk.Button(brow, text="Copy summary",
                        command=self._lib_summary)
        _b.pack(side="left", padx=3)
        self._tip(_b, "summary_btn")
        _b = ttk.Button(brow, text="Digest",
                        command=self._lib_digest)
        _b.pack(side="left", padx=3)
        self._tip(_b, "digest_btn")
        _b = ttk.Button(brow, text="Ghost packet",
                        command=self._lib_packet)
        _b.pack(side="left", padx=3)
        self._tip(_b, "packet_btn")
        _b = ttk.Button(brow, text="Compare two selected",
                        command=self._lib_compare)
        _b.pack(side="left", padx=3)
        self._tip(_b, "library_compare")
        ttk.Label(brow, text="Verdict:").pack(side="left", padx=(14, 2))
        _vtip = {wevidence.WORKS: "verdict_works",
                 wevidence.LOCKED: "verdict_locked",
                 wevidence.CRASHED: "verdict_crashed"}
        for key, label in ((wevidence.WORKS, "Works"),
                           (wevidence.LOCKED, "Locked up"),
                           (wevidence.CRASHED, "Crashed")):
            _b = ttk.Button(
                brow, text=label, width=11,
                command=lambda k=key: self._lib_verdict(k))
            _b.pack(side="left", padx=3)
            self._tip(_b, _vtip[key])
        cols = ("date", "game", "build", "duration", "lines",
                "episodes", "lost", "outcome", "verdict")
        self.tree = ttk.Treeview(frame, columns=cols, show="headings",
                                 height=18, selectmode="extended")
        for col, title, width in (
                ("date", "Date", 130), ("game", "Game", 70),
                ("build", "Build", 70), ("duration", "Duration", 80),
                ("lines", "Lines", 70), ("episodes", "Parks", 55),
                ("lost", "Lost pkts", 75), ("outcome", "Outcome", 110),
                ("verdict", "Nate's verdict", 130)):
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, anchor="center")
        self.tree.pack(fill="both", expand=True, padx=6, pady=4)
        self.tree.bind("<Double-1>", lambda _e: self._open_selected())
        self._lib_empty = ttk.Label(
            frame, style="Dim.TLabel", justify="center",
            text="No sessions yet.\nFinished runs file themselves "
                 "here on their own.")
        self._lib_sessions = []
        self._refresh_library()

    def _refresh_library(self):
        self.library = wsessions.SessionLibrary(self.core.outdir)
        self.library.scan()
        self._lib_sessions = self.library.search(
            self.search_var.get() if hasattr(self, "search_var") else "")
        if hasattr(self, "_lib_empty"):
            if self._lib_sessions:
                self._lib_empty.place_forget()
            else:
                self._lib_empty.place(in_=self.tree, relx=0.5,
                                      rely=0.38, anchor="center")
        for item in self.tree.get_children():
            self.tree.delete(item)
        for i, s in enumerate(self._lib_sessions):
            rec = self.verdicts.get(s.filename)
            vlabel = ""
            if rec and rec.get("verdict"):
                vlabel = wevidence.VERDICT_LABELS.get(
                    rec["verdict"], rec["verdict"])
                if (rec.get("note") or "").strip():
                    vlabel += " -- " + rec["note"].strip()
            self.tree.insert("", "end", iid=str(i), values=(
                s.date_str, s.game, s.build,
                wevidence.format_duration(s.duration_s)
                if s.duration_s else "--",
                s.line_count, len(s.episodes),
                s.lost_packets if s.lost_packets else "",
                s.outcome, vlabel))

    def _selected_sessions(self):
        out = []
        for iid in self.tree.selection():
            idx = int(iid)
            if 0 <= idx < len(self._lib_sessions):
                out.append(self._lib_sessions[idx])
        return out

    def _open_selected(self):
        sel = self._selected_sessions()
        if sel:
            TimelineWindow(self.root, sel[0], self.verdicts,
                           self.frame_store)

    def _lib_summary(self):
        sel = self._selected_sessions()
        if not sel:
            return
        text = wevidence.summary_for_session(sel[0], self.verdicts)
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status_var.set("Summary for %s copied." % sel[0].tag)

    def _lib_digest(self):
        sel = self._selected_sessions()
        if not sel or wdigest is None:
            return
        TextWindow(self.root, "Digest -- %s" % sel[0].tag,
                   wdigest.build_digest(sel[0], self.verdicts))

    def _lib_packet(self):
        sel = self._selected_sessions()
        if not sel or wpacket is None:
            return
        sess = sel[0]
        stem = wframes.capture_stem(sess.path)
        frames_dir = self.frame_store.session_dir(stem)
        path = wpacket.make_ghost_packet(
            sess, self.verdicts,
            frames_dir=frames_dir if os.path.isdir(frames_dir)
            else None)
        self.status_var.set("Ghost packet written: %s" % path)

    def _lib_verdict(self, verdict):
        for sess in self._selected_sessions():
            # preserve any note already stored for the session --
            # a verdict tap here must not silently erase the
            # one-liner Nate wrote on the live tab
            rec = self.verdicts.get(sess.filename)
            self.verdicts.set(
                sess.filename, verdict,
                note=rec.get("note", "") if rec else "")
        self._refresh_library()
        self._refresh_builds()

    def _lib_compare(self):
        sel = self._selected_sessions()
        if len(sel) != 2:
            messagebox.showinfo(
                "Compare", "Select exactly two sessions in the "
                "list, then Compare -- e.g. the same build twice, "
                "or build N against N+1.")
            return
        CompareWindow(self.root, sel[0], sel[1])

    def _search_in_captures(self):
        query = self.textsearch_var.get().strip()
        if not query or self.library is None:
            return
        hits, truncated = wsearch.search_captures(
            self.library.sessions, query)
        HitsWindow(self.root, query, hits, truncated, self.verdicts,
                   self.frame_store)

    # -- build history ---------------------------------------------------

    def _build_builds_tab(self):
        frame = ttk.Frame(self.notebook)
        self.notebook.add(frame, text="BUILDS")
        bar = ttk.Frame(frame, padding=6)
        bar.pack(fill="x")
        self.builds_info = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.builds_info).pack(side="left")
        _b = ttk.Button(bar, text="Open timeline",
                        command=self._builds_open)
        _b.pack(side="right", padx=3)
        self._tip(_b, "library_open")
        _b = ttk.Button(bar, text="Compare two selected",
                        command=self._builds_compare)
        _b.pack(side="right", padx=3)
        self._tip(_b, "builds_compare")
        cols = ("what", "duration", "outcome", "parks", "lost",
                "verdict")
        self.btree = ttk.Treeview(frame, columns=cols, show="tree",
                                  selectmode="extended")
        for col, title, width in (
                ("#0", "Game / build / run", 300),
                ("duration", "Duration", 90),
                ("outcome", "Outcome", 170), ("parks", "Parks", 60),
                ("lost", "Lost pkts", 80), ("verdict", "Verdict", 150)):
            self.btree.heading(col, text=title)
            self.btree.column(col, width=width,
                              anchor="w" if col == "#0" else "center")
        self.btree.pack(fill="both", expand=True, padx=6, pady=4)
        self.btree.bind("<Double-1>", lambda _e: self._builds_open())
        self._builds_empty = ttk.Label(
            frame, style="Dim.TLabel", justify="center",
            text="No runs yet.\nEvery finished session joins its "
                 "game and build here.")
        self._build_rows = {}       # iid -> Session (leaf rows only)
        self._refresh_builds()

    def _refresh_builds(self):
        if not hasattr(self, "btree"):
            return
        lib = wsessions.SessionLibrary(self.core.outdir)
        sessions = lib.scan()
        if hasattr(self, "_builds_empty"):
            if sessions:
                self._builds_empty.place_forget()
            else:
                self._builds_empty.place(in_=self.btree, relx=0.5,
                                         rely=0.38, anchor="center")
        history = whistory.build_history(sessions, self.verdicts)
        for item in self.btree.get_children():
            self.btree.delete(item)
        self._build_rows = {}
        n = [0]

        def nid():
            n[0] += 1
            return "b%d" % n[0]

        infos = []
        for game, builds in history.items():
            infos.append(whistory.game_summary(history, game))
            g_id = self.btree.insert("", "end", iid=nid(),
                                     text=game, values=("", "", "", "",
                                                        "", ""))
            for build, rows in builds.items():
                b_id = self.btree.insert(
                    g_id, "end", iid=nid(),
                    text="build %s -- %d run(s)" % (build, len(rows)),
                    values=("", "", "", "", "", ""))
                for row in rows:
                    leaf = self.btree.insert(
                        b_id, "end", iid=nid(), text=row["date_str"],
                        values=(
                            wevidence.format_duration(row["duration_s"]),
                            row["outcome_plain"], row["episodes"],
                            row["lost_packets"] or "",
                            row["verdict"] or ""))
                    self._build_rows[leaf] = row["session"]
        self.builds_info.set("  |  ".join(infos))

    def _builds_selected_sessions(self):
        return [self._build_rows[iid]
                for iid in self.btree.selection()
                if iid in self._build_rows]

    def _builds_open(self):
        sel = self._builds_selected_sessions()
        if sel:
            TimelineWindow(self.root, sel[0], self.verdicts,
                           self.frame_store)

    def _builds_compare(self):
        sel = self._builds_selected_sessions()
        if len(sel) != 2:
            messagebox.showinfo(
                "Compare", "Select exactly two runs (the leaf "
                "rows), then Compare.")
            return
        CompareWindow(self.root, sel[0], sel[1])

    # -- settings tab --------------------------------------------------
    # The form is built from wsettings.SETTING_INFO, so the labels
    # and one-line descriptions Nate reads here are the same words
    # the settings file documents -- one source of truth, and a
    # new setting appears here by adding its metadata there.

    def _build_capture_tab(self):
        """The 3DS CAPTURE screen (wcapturetab). If it cannot be
        built, the rest of The Witness still opens."""
        if wcapturetab is None:
            return
        try:
            self.capture = wcapturetab.build_tab(self, self.notebook)
            self.notebook.add(self.capture.frame, text="3DS CAPTURE")
        except Exception:
            import traceback
            self.capture = None
            sys_err = traceback.format_exc()
            fr = ttk.Frame(self.notebook)
            self.notebook.add(fr, text="3DS CAPTURE")
            ttk.Label(fr, text="The 3DS Capture screen could not start.",
                      font=_FONTS["base_bold"]).pack(padx=16, pady=(16, 4),
                                                     anchor="w")
            ttk.Label(fr, text="The rest of The Witness works. Details "
                      "for Ghost:", style="Dim.TLabel").pack(
                          padx=16, anchor="w")
            txt = tk.Text(fr, height=14, bg=FEED_BG, fg=FEED_FG)
            txt.pack(fill="both", expand=True, padx=16, pady=8)
            txt.insert("1.0", sys_err)
            txt.config(state="disabled")

    def _build_settings_tab(self):
        frame = ttk.Frame(self.notebook)
        self.notebook.add(frame, text="SETTINGS")
        bar = ttk.Frame(frame, padding=(10, 8))
        bar.pack(side="bottom", fill="x")
        ttk.Button(bar, text="Save settings", style="Accent.TButton",
                   command=self._settings_save).pack(side="left")
        ttk.Button(bar, text="Reset to defaults...",
                   command=self._settings_reset).pack(side="left",
                                                       padx=8)
        self._settings_note = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self._settings_note,
                  style="Dim.TLabel").pack(side="left", padx=6)
        canvas = tk.Canvas(frame, bg=BG, highlightthickness=0)
        vsb = ttk.Scrollbar(frame, orient="vertical",
                            command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = ttk.Frame(canvas, padding=16)
        win = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: canvas.configure(
            scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda _e: canvas.itemconfigure(
            win, width=_e.width))

        def _wheel(event):
            try:
                canvas.yview_scroll(
                    int(-event.delta / 120), "units")
            except tk.TclError:
                pass
        canvas.bind_all("<MouseWheel>", _wheel)

        self._set_vars = {}
        info = wsettings.SETTING_INFO
        sections = []
        for meta in info.values():
            if meta["section"] not in sections:
                sections.append(meta["section"])
        for section in sections:
            keys = [k for k, m in info.items()
                    if m["section"] == section and k != "geometry"]
            if not keys:
                continue
            ttk.Label(inner, text=section.upper(),
                      style="Dim.TLabel",
                      font=_FONTS["small_bold"]).pack(
                          anchor="w", pady=(14, 2))
            ttk.Separator(inner, orient="horizontal").pack(
                fill="x", pady=(0, 8))
            for key in keys:
                meta = info[key]
                blk = ttk.Frame(inner)
                blk.pack(fill="x", pady=(2, 10))
                ttk.Label(blk, text=meta["label"],
                          font=_FONTS["base_bold"]).pack(anchor="w")
                desc = meta["description"]
                if meta.get("restart_note"):
                    desc += " " + meta["restart_note"]
                ttk.Label(blk, text=desc, style="Dim.TLabel",
                          wraplength=760).pack(anchor="w",
                                               pady=(1, 4))
                row = ttk.Frame(blk)
                row.pack(anchor="w")
                cur = self.settings.get(key, wsettings.DEFAULTS[key])
                kind = meta["kind"]
                if kind == "bool":
                    var = tk.BooleanVar(value=bool(cur))
                    ttk.Checkbutton(row, variable=var).pack(
                        side="left")
                elif kind == "choice":
                    var = tk.StringVar(value=str(cur))
                    ttk.Combobox(row, textvariable=var,
                                 values=list(meta["choices"]),
                                 state="readonly", width=16).pack(
                                     side="left")
                elif kind == "path":
                    var = tk.StringVar(value=str(cur))
                    ttk.Entry(row, textvariable=var, width=52).pack(
                        side="left")
                    if key == "outdir":
                        ttk.Button(
                            row, text="Choose...",
                            command=self._settings_choose_outdir
                            ).pack(side="left", padx=4)
                elif kind == "int":
                    var = tk.StringVar(value=str(cur))
                    ttk.Entry(row, textvariable=var, width=10).pack(
                        side="left")
                else:
                    var = tk.StringVar(value=str(cur))
                    ttk.Entry(row, textvariable=var, width=30).pack(
                        side="left")
                self._set_vars[key] = var
                tip_name = {"port": "port", "bind": "bind",
                            "outdir": "captures_folder",
                            "sound_cues": "sound_cues",
                            "beep_on_park": "beep_on_park",
                            "flash_on_park": "flash_on_park",
                            "tray_icon": "tray_icon",
                            "start_minimized": "start_minimized",
                            "show_feed": "feed_toggle",
                            "show_plain": "plain_toggle"}.get(key)
                if tip_name:
                    for child in row.winfo_children():
                        self._tip(child, tip_name)

    def _settings_choose_outdir(self):
        chosen = filedialog.askdirectory(
            title="Captures folder",
            initialdir=self._set_vars["outdir"].get()
            or self.core.outdir)
        if chosen:
            self._set_vars["outdir"].set(chosen)

    def _settings_save(self):
        for key, var in self._set_vars.items():
            meta = wsettings.SETTING_INFO[key]
            if meta["kind"] == "bool":
                self.settings[key] = bool(var.get())
            elif meta["kind"] == "int":
                try:
                    self.settings[key] = int(var.get())
                except (ValueError, tk.TclError):
                    pass
            else:
                self.settings[key] = var.get()
        if self.capture is not None:
            self.capture.apply_preview_settings()
        # a captures-folder change is a core rebuild, not a value
        new_outdir = self.settings.get("outdir")
        if new_outdir and new_outdir != self.core.outdir:
            self._set_outdir(new_outdir)
        # keep the header controls that mirror these keys honest
        self.beep_var.set(bool(self.settings["beep_on_park"]))
        self.flash_var.set(bool(self.settings["flash_on_park"]))
        self.sound_var.set(bool(self.settings["sound_cues"]))
        self.port_var.set(str(self.settings["port"]))
        wsound.enabled = bool(self.settings["sound_cues"])
        wsound.volume = self.settings.get("sound_volume", "medium")
        self._save_settings()
        # theme + text size: ttk styles follow at once; widgets
        # already built keep their fonts/colours until restart --
        # the note below says exactly that
        _set_palette(self.settings.get("theme", "dark"),
                     self.settings.get("text_size", "normal"))
        apply_theme(self.root)
        self.root.configure(background=BG)
        self._settings_note.set(
            "Saved. Anything whose description mentions Stop and "
            "Start, or the next start, applies then -- everything "
            "else is live now.")

    def _settings_reset(self):
        if wdialogs is not None:
            ok = wdialogs.confirm(
                self.root, "Reset settings",
                "Put every setting back to how The Witness ships?\n"
                "Your captures, verdicts and notes are not touched.")
        else:
            ok = messagebox.askyesno(
                "Reset settings",
                "Put every setting back to how The Witness ships? "
                "Your captures, verdicts and notes are not touched.")
        if not ok:
            return
        defaults = wsettings.reset_defaults()
        self.settings.update(defaults)
        if self.capture is not None:
            self.capture.apply_preview_settings()
        for key, var in self._set_vars.items():
            if wsettings.SETTING_INFO[key]["kind"] == "bool":
                var.set(bool(defaults[key]))
            else:
                var.set(str(defaults[key]))
        self.beep_var.set(bool(defaults["beep_on_park"]))
        self.flash_var.set(bool(defaults["flash_on_park"]))
        self.sound_var.set(bool(defaults["sound_cues"]))
        self.port_var.set(str(defaults["port"]))
        wsound.enabled = bool(defaults["sound_cues"])
        wsound.volume = defaults.get("sound_volume", "medium")
        self._settings_note.set(
            "Defaults restored. Restart The Witness to apply "
            "everything.")

    # -- help tab --------------------------------------------------------

    def _build_help_tab(self):
        frame = ttk.Frame(self.notebook)
        self.notebook.add(frame, text="HELP")
        if whelp is None:
            ttk.Label(frame, text="Help is not available in this "
                                  "build.").pack(padx=12, pady=12)
            return
        left = ttk.Frame(frame, padding=8)
        left.pack(side="left", fill="y")
        self.help_list = tk.Listbox(
            left, activestyle="none", width=38, font=_FONTS["base"],
            bg=SURFACE, fg=INK, selectbackground=SEL_BG,
            selectforeground=INK, highlightthickness=0,
            borderwidth=0)
        self.help_list.pack(fill="y", expand=True)
        for title, _body in whelp.HELP_SECTIONS:
            self.help_list.insert("end", title)
        right = ttk.Frame(frame, padding=12)
        right.pack(side="left", fill="both", expand=True)
        self.help_title = ttk.Label(right, text="",
                                    style="Title.TLabel")
        self.help_title.pack(anchor="w", pady=(0, 8))
        txt_frame = ttk.Frame(right)
        txt_frame.pack(fill="both", expand=True)
        self.help_text = tk.Text(
            txt_frame, wrap="word", font=_FONTS["base"], bg=SURFACE,
            fg=INK, relief="flat", borderwidth=0,
            highlightthickness=1, highlightbackground=BORDER,
            highlightcolor=ACCENT, padx=10, pady=8)
        hsb = ttk.Scrollbar(txt_frame, command=self.help_text.yview)
        self.help_text.configure(yscrollcommand=hsb.set)
        self.help_text.pack(side="left", fill="both", expand=True)
        hsb.pack(side="right", fill="y")
        self.help_list.bind("<<ListboxSelect>>", self._help_show)
        self.help_list.selection_set(0)
        self._help_show()

    def _help_show(self, _event=None):
        sel = self.help_list.curselection()
        if not sel:
            return
        title, body = whelp.HELP_SECTIONS[sel[0]]
        self.help_title.config(text=title)
        self.help_text.config(state="normal")
        self.help_text.delete("1.0", "end")
        self.help_text.insert("1.0", body.replace(
            "{VERSION}", APP_VERSION))
        self.help_text.config(state="disabled")


class TextWindow(object):
    """A read-only text window (digests, and anything like them)."""

    def __init__(self, master, title, text):
        self.win = tk.Toplevel(master)
        self.win.title("THE WITNESS -- %s" % title)
        self.win.geometry("760x600")
        _esc_bind(self.win)
        body = tk.Text(self.win, wrap="word", font=_FONTS["mono"],
                       bg=FEED_BG, fg=FEED_FG, relief="flat",
                       borderwidth=0)
        body.pack(fill="both", expand=True, padx=6, pady=6)
        body.insert("end", text)
        body.config(state="disabled")


class HitsWindow(object):
    """Full-text search results: session + line, click to open."""

    def __init__(self, master, query, hits, truncated, verdicts,
                 frame_store):
        self.hits = hits
        self.verdicts = verdicts
        self.frame_store = frame_store
        self.win = tk.Toplevel(master)
        self.win.title("THE WITNESS -- lines matching %r" % query)
        self.win.geometry("900x480")
        _esc_bind(self.win)
        head = ttk.Frame(self.win, padding=6)
        head.pack(fill="x")
        ttk.Label(head, text="%d hit(s)%s"
                  % (len(hits),
                     " -- list truncated, narrow the search"
                     if truncated else "")).pack(anchor="w")
        self.list = tk.Listbox(self.win, font=("Consolas", 9),
                               bg=SURFACE, fg=INK, relief="flat",
                               highlightthickness=0,
                               selectbackground=SEL_BG,
                               selectforeground=INK)
        self.list.pack(fill="both", expand=True, padx=6, pady=4)
        for hit in hits:
            text = hit.text
            if len(text) > 150:
                text = text[:147] + "..."
            self.list.insert("end", "%s :%d  %s"
                             % (hit.filename, hit.line_no, text))
        self.list.bind("<Double-1>", self._open)

    def _open(self, _event):
        sel = self.list.curselection()
        if sel:
            TimelineWindow(self.win, self.hits[sel[0]].session,
                           self.verdicts, self.frame_store)


class TimelineWindow(object):
    """Scrub one session: dwell-over-time, episodes, ring lines."""

    W = 880
    H = 260
    PAD_L = 56
    PAD_R = 12
    PAD_T = 14
    PAD_B = 26

    def __init__(self, master, session, verdicts=None, frame_store=None):
        self.session = session
        self.verdicts = verdicts
        self.frame_store = frame_store
        self.win = tk.Toplevel(master)
        self.win.title("THE WITNESS -- %s (%s)"
                       % (session.tag, session.filename))
        self.win.geometry("920x600")
        _esc_bind(self.win)
        head = ttk.Frame(self.win, padding=6)
        head.pack(fill="x")
        ttk.Label(head, text="%s -- %s -- %s -- outcome %s -- "
                  "%d lines, %.0f s, %d park episode(s), "
                  "%d datagram(s) lost"
                  % (session.tag, session.date_str,
                     session.banner or "(no banner)",
                     session.outcome, session.line_count,
                     session.duration_s, len(session.episodes),
                     session.lost_packets),
                  font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
        brow = ttk.Frame(self.win, padding=(6, 0))
        brow.pack(fill="x")
        if wdigest is not None:
            ttk.Button(brow, text="Digest",
                       command=self._digest).pack(side="left", padx=3)
        if wpacket is not None:
            ttk.Button(brow, text="Ghost packet",
                       command=self._packet).pack(side="left", padx=3)
        ttk.Button(brow, text="Copy summary",
                   command=self._summary).pack(side="left", padx=3)
        if frame_store is not None:
            vdir = frame_store.session_dir(
                wframes.capture_stem(session.path))
            self._video_entries = wvideo.load_video_index(vdir)
            if self._video_entries:
                ttk.Button(
                    brow, text="Watch recording (%d frames)"
                    % len(self._video_entries),
                    command=lambda d=vdir: WatchWindow(
                        self.win, d,
                        wvideo.load_video_index(d))).pack(
                            side="left", padx=3)
        body = ttk.Frame(self.win)
        body.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(body, width=self.W, height=self.H,
                                bg=FEED_BG, highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True,
                         padx=6, pady=4)
        self.canvas.bind("<Button-1>", self._on_canvas_click)
        self._draw_after = None
        self._plot = None           # (t0, span, iw) from the last draw
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        side = ttk.Frame(body)
        side.pack(side="left", fill="both", expand=True, padx=4)
        ttk.Label(side, text="Park episodes (click to inspect):").pack(
            anchor="w")
        self.ep_list = tk.Listbox(side, height=8, font=("Consolas", 9),
                                  bg=SURFACE, fg=INK, relief="flat",
                                  highlightthickness=0,
                                  selectbackground=SEL_BG,
                                  selectforeground=INK)
        self.ep_list.pack(fill="x")
        for i, ep in enumerate(session.episodes):
            self.ep_list.insert(
                "end", "#%d  t=%.0f s  peak %.1f s  @ %s  (%d ring lines)"
                % (i + 1, (ep.start_t or 0) / 1000.0
                   - self._t0_s(), ep.peak_dwell / 1000.0,
                   ep.waypoint or "?", len(ep.ring_lines)))
        self.ep_list.bind("<<ListboxSelect>>", self._on_episode_select)
        ttk.Label(side, text="Transition ring (the road into the park):"
                  ).pack(anchor="w", pady=(8, 0))
        self.ring_text = tk.Text(side, wrap="word", height=14,
                                 font=("Consolas", 8), bg=FEED_BG,
                                 fg=FEED_FG, insertbackground=ACCENT,
                                 relief="flat", borderwidth=0,
                                 highlightthickness=1,
                                 highlightbackground=BORDER,
                                 highlightcolor=ACCENT)
        self.ring_text.pack(fill="both", expand=True)
        if frame_store is not None:
            frames = frame_store.frames_for(
                wframes.capture_stem(session.path))
            if frames:
                ttk.Label(side, text="Saved frames (double-click "
                          "to save a copy):").pack(anchor="w",
                                                    pady=(8, 0))
                self.frame_list = tk.Listbox(
                    side, height=4, font=("Consolas", 8), bg=SURFACE,
                    fg=INK, relief="flat", highlightthickness=0,
                    selectbackground=SEL_BG, selectforeground=INK)
                self.frame_list.pack(fill="x")
                self._frame_paths = frames
                for p in frames:
                    self.frame_list.insert("end", os.path.basename(p))
                self.frame_list.bind("<Double-1>", self._save_frame)
        self._draw()

    def _digest(self):
        TextWindow(self.win, "Digest -- %s" % self.session.tag,
                   wdigest.build_digest(self.session, self.verdicts))

    def _packet(self):
        stem = wframes.capture_stem(self.session.path)
        frames_dir = None
        if self.frame_store is not None:
            cand = self.frame_store.session_dir(stem)
            frames_dir = cand if os.path.isdir(cand) else None
        path = wpacket.make_ghost_packet(self.session, self.verdicts,
                                         frames_dir=frames_dir)
        messagebox.showinfo("Ghost packet", "Written:\n%s" % path,
                            parent=self.win)

    def _summary(self):
        text = wevidence.summary_for_session(self.session,
                                             self.verdicts)
        self.win.clipboard_clear()
        self.win.clipboard_append(text)

    def _save_frame(self, _event):
        sel = self.frame_list.curselection()
        if not sel:
            return
        src = self._frame_paths[sel[0]]
        dest = filedialog.asksaveasfilename(
            title="Save frame as PNG",
            initialfile=os.path.basename(src),
            defaultextension=".png",
            filetypes=(("PNG image", "*.png"),), parent=self.win)
        if dest:
            shutil.copyfile(src, dest)

    def _on_canvas_resize(self, _event):
        """Redraw at most every 150 ms while the window is dragged:
        the graph is static session data, so per-event redraws are
        pure waste."""
        if self._draw_after is not None:
            self.win.after_cancel(self._draw_after)
        self._draw_after = self.win.after(150, self._draw)

    def _t0_s(self):
        for s in self.session.samples:
            if s["t"] is not None:
                return s["t"] / 1000.0
        return 0.0

    def _draw(self):
        self._draw_after = None
        c = self.canvas
        c.delete("all")
        width = max(c.winfo_width(), 200)
        height = max(c.winfo_height(), 120)
        samples = [s for s in self.session.samples
                   if s["t"] is not None and s["engdwell"] is not None]
        if not samples:
            c.create_text(width // 2, height // 2, fill=DIM,
                          text="(no W31 samples in this capture)")
            return
        t0 = samples[0]["t"]
        t1 = max(s["t"] for s in samples)
        span = max(1, t1 - t0)
        peak = max(max(s["engdwell"] for s in samples),
                   wcore.PARK_DWELL_MS * 2)
        iw = width - self.PAD_L - self.PAD_R
        ih = height - self.PAD_T - self.PAD_B
        self._plot = (t0, span, iw)

        def X(t):
            return self.PAD_L + iw * (t - t0) / span

        def Y(d):
            return self.PAD_T + ih * (1.0 - min(d, peak) / peak)

        # park threshold line
        c.create_line(self.PAD_L, Y(wcore.PARK_DWELL_MS),
                      width - self.PAD_R, Y(wcore.PARK_DWELL_MS),
                      fill="#d42b2b", dash=(4, 3))
        c.create_text(4, Y(wcore.PARK_DWELL_MS), anchor="w",
                      fill="#d42b2b", text="2 s")
        c.create_text(4, Y(0), anchor="w", fill=DIM, text="0")
        # episode spans
        for ep in self.session.episodes:
            if ep.start_t is None:
                continue
            end_t = ep.end_t if ep.end_t is not None else ep.start_t
            c.create_rectangle(X(ep.start_t), self.PAD_T,
                               X(end_t), self.PAD_T + ih,
                               fill="#3a1515", outline="")
        # dwell polyline
        pts = []
        for s in samples:
            pts += [X(s["t"]), Y(s["engdwell"])]
        if len(pts) >= 4:
            c.create_line(*pts, fill=INK, width=1)
        # gap markers: amber ticks at the sample that proved the loss
        for idx, lost in self.session.gaps:
            if idx < len(self.session.samples):
                s = self.session.samples[idx]
                if s["t"] is not None:
                    c.create_line(X(s["t"]), self.PAD_T,
                                  X(s["t"]), self.PAD_T + ih,
                                  fill="#e8a33d", width=2)
                    c.create_text(X(s["t"]), self.PAD_T + ih + 10,
                                  fill="#e8a33d", text="-%d" % lost,
                                  font=("TkDefaultFont", 7))
        c.create_text(self.PAD_L, self.PAD_T + ih + 10, anchor="w",
                      fill=DIM,
                      text="dwell over time -- red band: park episode; "
                           "amber tick: datagram gap")

    def _on_canvas_click(self, event):
        # select the episode whose span contains the click's x,
        # using the geometry the last draw actually used
        if not self._plot:
            return
        t0, span, iw = self._plot
        frac = (event.x - self.PAD_L) / float(iw)
        if frac < 0 or frac > 1:
            return
        t_click = t0 + frac * span
        for i, ep in enumerate(self.session.episodes):
            if ep.start_t is None:
                continue
            end_t = ep.end_t if ep.end_t is not None else ep.start_t
            if ep.start_t - 2500 <= t_click <= end_t + 2500:
                self.ep_list.selection_clear(0, "end")
                self.ep_list.selection_set(i)
                self._show_episode(i)
                return

    def _on_episode_select(self, _event):
        sel = self.ep_list.curselection()
        if sel:
            self._show_episode(sel[0])

    def _show_episode(self, i):
        ep = self.session.episodes[i]
        self.ring_text.delete("1.0", "end")
        if ep.ring_lines:
            self.ring_text.insert("end", "\n".join(ep.ring_lines))
        else:
            self.ring_text.insert(
                "end", "(no W31RING lines attached to this episode -- "
                       "the ring dump may have been lost in a gap, or "
                       "the episode ended before the 2 s dump in a "
                       "later protocol revision)")


class WatchWindow(object):
    """Replay a recorded live-view sequence (protocol v3): the
    frames Nate actually saw, at the cadence they arrived. This
    is the 'watch the run' surface -- the moment a bug happened,
    on the PC, without a phone camera pointed at a console."""

    def __init__(self, master, frames_dir, entries):
        self.dir = frames_dir
        self.entries = entries
        self.idx = 0
        self.playing = False
        self._after = None
        self.win = tk.Toplevel(master)
        self.win.title("THE WITNESS -- watch the run (%d frames)"
                       % len(entries))
        _esc_bind(self.win)
        self.img_lbl = tk.Label(self.win, text="(no frame)",
                                bg=FEED_BG, fg=DIM, width=60,
                                height=8)
        self.img_lbl.pack(padx=6, pady=6)
        bar = ttk.Frame(self.win, padding=(6, 0))
        bar.pack(fill="x")
        self.play_btn = ttk.Button(bar, text="Play",
                                   command=self._toggle)
        self.play_btn.pack(side="left", padx=3)
        self.pos_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.pos_var).pack(
            side="left", padx=6)
        self.scale = tk.Scale(
            self.win, from_=0, to=max(0, len(entries) - 1),
            orient="horizontal", showvalue=False,
            command=self._on_scrub, bg=BG, fg=INK,
            highlightthickness=0, troughcolor=SURFACE)
        self.scale.pack(fill="x", padx=6, pady=(2, 6))
        _attach_tip(self.scale, "timeline_scrub")
        self.win.protocol("WM_DELETE_WINDOW", self._close)
        self._show(0)

    def _gap_ms(self, i):
        """Replay delay after entry i: the recorded arrival gap,
        clamped -- a nine-minute load does not replay in real
        time, and a burst does not replay as a slideshow of one."""
        if i + 1 >= len(self.entries):
            return 200
        try:
            a = datetime.datetime.fromisoformat(
                self.entries[i]["rx"])
            b = datetime.datetime.fromisoformat(
                self.entries[i + 1]["rx"])
            ms = (b - a).total_seconds() * 1000.0
        except (TypeError, ValueError, KeyError):
            return 200
        return int(min(1000, max(50, ms)))

    def _show(self, i):
        if not self.entries:
            return
        self.idx = max(0, min(i, len(self.entries) - 1))
        e = self.entries[self.idx]
        path = os.path.join(self.dir, e["file"])
        try:
            img = tk.PhotoImage(file=path)
        except tk.TclError:
            img = None
        if img is not None:
            if img.width() < 400:
                img = img.zoom(max(1, 400 // img.width()))
            self._photo = img
            self.img_lbl.config(image=img, text="", width=0,
                                height=0)
        self.pos_var.set(
            "frame %s -- %d of %d%s"
            % (e.get("frame"), self.idx + 1, len(self.entries),
               " -- PARTIAL" if e.get("partial") else ""))
        self.scale.set(self.idx)

    def _on_scrub(self, _val):
        self._show(int(float(self.scale.get())))

    def _step(self):
        if not self.playing:
            return
        if self.idx + 1 >= len(self.entries):
            self._toggle()
            return
        self._show(self.idx + 1)
        self._after = self.win.after(self._gap_ms(self.idx),
                                     self._step)

    def _toggle(self):
        self.playing = not self.playing
        self.play_btn.config(text="Pause" if self.playing
                             else "Play")
        if self.playing:
            self._step()
        elif self._after is not None:
            self.win.after_cancel(self._after)
            self._after = None

    def _close(self):
        self.playing = False
        if self._after is not None:
            try:
                self.win.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        self.win.destroy()


class CompareWindow(object):
    """Overlay two sessions' dwell timelines: did the new build
    park at the same place as the old one?"""

    PAD_L = 56
    PAD_R = 12
    PAD_T = 14
    PAD_B = 26

    def __init__(self, master, a, b):
        self.a, self.b = a, b
        self.win = tk.Toplevel(master)
        self.win.title("THE WITNESS -- compare %s vs %s"
                       % (a.tag, b.tag))
        self.win.geometry("920x520")
        _esc_bind(self.win)
        head = ttk.Frame(self.win, padding=6)
        head.pack(fill="x")
        ttk.Label(head, text="white: %s (%s)      gold: %s (%s)"
                  % (a.tag, a.date_str, b.tag, b.date_str),
                  font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
        ttk.Label(head, text=whistory.compare_verdict(a, b),
                  style="Dim.TLabel").pack(anchor="w")
        self.canvas = tk.Canvas(self.win, bg=FEED_BG,
                                highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, padx=6, pady=4)
        self._draw_after = None
        self.canvas.bind("<Configure>", self._on_resize)
        self._draw()

    def _on_resize(self, _event):
        if self._draw_after is not None:
            self.win.after_cancel(self._draw_after)
        self._draw_after = self.win.after(150, self._draw)

    def _draw(self):
        self._draw_after = None
        c = self.canvas
        c.delete("all")
        width = max(c.winfo_width(), 200)
        height = max(c.winfo_height(), 120)
        sa = whistory.dwell_series(self.a)
        sb = whistory.dwell_series(self.b)
        if not sa and not sb:
            c.create_text(width // 2, height // 2, fill=DIM,
                          text="(neither capture has W31 samples)")
            return
        span = max([t for t, _d in sa] + [t for t, _d in sb] + [1.0])
        peak = max([d for _t, d in sa] + [d for _t, d in sb]
                   + [wcore.PARK_DWELL_MS * 2])
        iw = width - self.PAD_L - self.PAD_R
        ih = height - self.PAD_T - self.PAD_B

        def X(t):
            return self.PAD_L + iw * t / span

        def Y(d):
            return self.PAD_T + ih * (1.0 - min(d, peak) / peak)

        c.create_line(self.PAD_L, Y(wcore.PARK_DWELL_MS),
                      width - self.PAD_R, Y(wcore.PARK_DWELL_MS),
                      fill="#d42b2b", dash=(4, 3))
        c.create_text(4, Y(wcore.PARK_DWELL_MS), anchor="w",
                      fill="#d42b2b", text="2 s")
        for series, colour in ((sa, INK), (sb, ACCENT)):
            pts = []
            for t, d in series:
                pts += [X(t), Y(d)]
            if len(pts) >= 4:
                c.create_line(*pts, fill=colour, width=1)
        for sess, colour in ((self.a, INK), (self.b, ACCENT)):
            for t, wp in whistory.park_points(sess):
                c.create_oval(X(t) - 4, Y(wcore.PARK_DWELL_MS) - 4,
                              X(t) + 4, Y(wcore.PARK_DWELL_MS) + 4,
                              fill="#d42b2b", outline=colour)
                c.create_text(X(t), Y(wcore.PARK_DWELL_MS) - 12,
                              fill=colour, text=wp or "?",
                              font=("TkDefaultFont", 7))
        c.create_text(self.PAD_L, self.PAD_T + ih + 10, anchor="w",
                      fill=DIM,
                      text="dwell over session time, both runs "
                           "aligned at their first sample -- red "
                           "dots: park episodes, labelled by waypoint")


def run(port=None, bind=None, outdir=None):
    settings = wsettings.load()
    if port is not None:
        settings["port"] = port
    if bind is not None:
        settings["bind"] = bind
    if outdir is not None:
        settings["outdir"] = outdir
    os.makedirs(settings["outdir"], exist_ok=True)
    _set_palette(settings.get("theme", "dark"),
                 settings.get("text_size", "normal"))
    root = tk.Tk()
    # No raw tracebacks, ever: a Tk callback error would
    # otherwise print to a console the windowed launcher does
    # not have (i.e. vanish, or worse, kill the window's trust).
    # The first few become a plain-language dialog with the
    # traceback folded into its details, where Nate can send it
    # on; repeats are counted, not re-shown.
    _err = {"n": 0, "busy": False}

    def _on_callback_error(exc, val, tb):
        if wdialogs is None or _err["busy"] or _err["n"] >= 3:
            return
        _err["busy"] = True
        _err["n"] += 1
        try:
            import traceback
            wdialogs.show_error(
                root, "Something went wrong",
                "The Witness hit a problem it didn't expect. "
                "Your captures are safe on disk. If it keeps "
                "happening, open the details below and send them "
                "to Ghost with your next packet.",
                details="".join(traceback.format_exception(
                    exc, val, tb)))
        except Exception:
            pass
        finally:
            _err["busy"] = False

    root.report_callback_exception = _on_callback_error
    apply_theme(root)
    set_window_icon(root)
    try:
        WitnessApp(root, settings)
    except Exception:
        if wdialogs is not None:
            import traceback
            try:
                wdialogs.show_error(
                    root, "The Witness couldn't start",
                    "Something stopped The Witness from opening. "
                    "Your captures are safe on disk. Send the "
                    "details below to Ghost.",
                    details=traceback.format_exc())
            except Exception:
                pass
        root.destroy()
        return 1
    root.mainloop()
    return 0
