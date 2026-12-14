"""THE WITNESS -- the 3DS CAPTURE screen.

Shows the live picture of the New 3DS (top + bottom screen) that the
3DS Capture module streams over Wi-Fi, inside The Witness, so there is
no separate viewer to run.

Two layers, so the selftest can drive everything without a window:

  CaptureController   no Tk. Owns a wcapture.CaptureCore (the WCF2
                      receiver + decoder: its own threads, so the
                      window never waits on the network), the newest
                      frame of each screen, fps / kbps / drop numbers,
                      screenshots, the .avi recorder, the optional OBS
                      feed and the capture.log reader.
  CaptureTab          the Tk screen, built in The Witness's own style
                      (wtheme palette + fonts, state banner, tooltips).
                      It only paints what the controller hands it.

Nothing here blocks the UI thread: frames arrive on wcapture's socket
and decode threads, recordings are written by a worker thread of
their own, and capture.log files are parsed on a worker thread too.

Reused, not copied: wcapture (receiver/decoder/discovery),
spike2-full/viewer_extras.py (AVI recorder, OBS feed) and
tools/parse_capture_log.py (capture.log reader). If a sibling folder
is missing (Witness copied on its own), the matching button says so
in plain words instead of failing.
"""

import collections
import os
import queue
import struct
import subprocess
import sys
import threading
import time
import zlib

import wcapture
import wtheme

APP_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(APP_DIR)


def _import_sibling(subdir, name):
    """Import REPO_DIR/subdir/name.py, or None when it isn't there.
    The sibling folders belong to the 3DS-Capture repo; Witness works
    without them (the matching feature just reports it is missing)."""
    folder = os.path.join(REPO_DIR, subdir)
    if not os.path.isfile(os.path.join(folder, name + ".py")):
        return None
    if folder not in sys.path:
        sys.path.append(folder)
    try:
        return __import__(name)
    except Exception:
        return None


viewer_extras = _import_sibling("spike2-full", "viewer_extras")
parse_capture_log = _import_sibling("tools", "parse_capture_log")

RECORD_QUEUE_MAX = 240       # frames waiting for the recorder thread
OBS_PORT = 8090
SCREEN_TITLES = {0: "Top screen", 1: "Bottom screen"}

# core state word -> the Witness state word that carries its colour
_STATE_MAP = {
    wcapture.ST_STREAMING: wtheme.WORKING,
    wcapture.ST_DISCOVERING: wtheme.LOADING,     # == ST_CONNECTING
    wcapture.ST_DISCONNECTED: wtheme.DISCONNECTED,
    wcapture.ST_DARK: wtheme.STALE,
    wcapture.ST_IDLE: wtheme.IDLE,
}

PLAIN_STATE = {
    wtheme.WORKING: "Streaming",
    wtheme.LOADING: "Looking for your 3DS",
    wtheme.DISCONNECTED: "Disconnected",
    wtheme.STALE: "Picture stopped",
    wtheme.IDLE: "Not connected",
}


def png_bytes(rgb, w, h):
    """A PNG file from raw RGB bytes, standard library only (so
    screenshots never depend on Pillow)."""
    raw = b"".join(b"\x00" + rgb[y * w * 3:(y + 1) * w * 3]
                   for y in range(h))

    def chunk(tag, data):
        body = tag + data
        return (struct.pack(">I", len(data)) + body
                + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6))
            + chunk(b"IEND", b""))


def open_in_file_manager(path):
    """Open a folder in Explorer / Finder / the desktop's file
    manager. Returns True when something was launched."""
    try:
        if os.name == "nt":
            os.startfile(path)                       # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path],
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def summarise_log_text(text):
    """capture.log text -> (ok, [plain-English lines]). Uses the
    repo's parse_capture_log, so the Witness screen and the command
    line tool can never disagree."""
    if parse_capture_log is None:
        return False, ["The capture.log reader (tools/parse_capture_log.py) "
                       "was not found next to this copy of The Witness."]
    p = parse_capture_log.parse(text)
    if not (p["boot"] or p["stats"] or p["selftests"] or p["capture_events"]
            or p["paths"] or p["probe_verdict"]):
        return False, ["That file doesn't look like a 3DS Capture log "
                       "(no 3DSCAP lines in it). Pick the capture.log from "
                       "the 3ds-capture folder on your SD card."]
    s = parse_capture_log.summarise(p)
    return True, parse_capture_log.plain_summary(p, s)


class _RecordWorker(object):
    """Writes recorded frames on its own thread, so neither the
    decoder thread nor the window ever waits on the disk."""

    def __init__(self, recorder):
        self.recorder = recorder
        self.q = queue.Queue(maxsize=RECORD_QUEUE_MAX)
        self.dropped = 0
        self.frames = 0
        self.error = ""
        self._t = threading.Thread(target=self._run, daemon=True,
                                   name="wcapturetab-record")
        self._t.start()

    def offer(self, sid, payload, w, h, rgb):
        try:
            self.q.put_nowait((sid, payload, w, h, rgb))
        except queue.Full:
            self.dropped += 1

    def _run(self):
        while True:
            item = self.q.get()
            if item is None:
                return
            try:
                self.recorder.add(*item)
                self.frames += 1
            except Exception as exc:         # disk full, no Pillow...
                self.error = str(exc) or exc.__class__.__name__

    def finish(self):
        self.q.put(None)
        self._t.join(timeout=15)
        return self.recorder.close()


class CaptureController(object):
    """Everything the 3DS CAPTURE screen does, without a window."""

    def __init__(self, settings, outdir, core=None, save_settings=None):
        self.settings = settings
        self.outdir = outdir
        self._save_settings = save_settings or (lambda: None)
        self.core = core or wcapture.CaptureCore(
            last_ip=settings.get("capture_last_ip", ""),
            data_port=int(settings.get("capture_port", 39733)),
            autoconnect=bool(settings.get("capture_autoconnect", False)))
        self.core.frame_sinks.append(self._frame_sink)
        self.latest = {}                  # sid -> (counter, w, h, rgb)
        self.fresh = set()                # screens with an unpainted frame
        self._samples = collections.deque(maxlen=64)   # (t, received)
        self._worker = None
        self.record_started = None
        self.record_paths = []
        self.hub = None
        self.log_result = None            # (ok, [lines]) when ready
        self.log_busy = False
        self._log_q = queue.Queue()
        self.notes = collections.deque(maxlen=20)
        self.last_note = ""
        self.persisted_ip = ""
        self.started = False

    # -- folders ----------------------------------------------------

    @property
    def folder(self):
        """Where screenshots and recordings go (created on demand)."""
        return os.path.join(self.outdir, "3ds-capture")

    def ensure_folder(self):
        os.makedirs(self.folder, exist_ok=True)
        return self.folder

    def set_outdir(self, outdir):
        self.outdir = outdir

    # -- lifecycle --------------------------------------------------

    def start(self):
        if self.started:
            return
        self.started = True
        self.core.start()
        if self.settings.get("capture_obs"):
            self.set_obs(True)

    def stop(self):
        if self.record_started is not None:
            self.record_toggle()
        self.set_obs(False)
        self.core.stop()
        self.started = False

    def note(self, text):
        self.last_note = text
        self.notes.append(text)

    # -- connect / disconnect ----------------------------------------

    def connect_auto(self):
        self.core.connect_auto()
        self.note("Looking for your 3DS on the network...")

    def connect_manual(self, ip):
        """Raises ValueError (plain text) for an address that isn't one."""
        ip = (ip or "").strip()
        if not ip:
            raise ValueError("Type your 3DS's address first, for example "
                             "192.168.1.50 (the 3DS Capture launcher shows it).")
        try:
            self.core.connect_manual(ip)
        except ValueError:
            raise ValueError("%r isn't an IPv4 address. It looks like "
                             "192.168.1.50." % ip) from None
        self.note("Connecting to %s..." % ip)

    def disconnect(self):
        self.core.disconnect()
        self.note("Disconnected.")

    # -- frames ------------------------------------------------------

    def _frame_sink(self, sid, payload, w, h, rgb):
        """Runs on the decode thread: hand off and return at once."""
        worker = self._worker
        if worker is not None:
            worker.offer(sid, payload, w, h, rgb)
        hub = self.hub
        if hub is not None:
            try:
                hub.publish(sid, payload)
            except Exception:
                pass

    def pump(self):
        """Drain the core's events (call from the UI poll). Returns
        the set of screens that have a new frame to paint."""
        changed = set()
        while True:
            try:
                ev = self.core.events.get_nowait()
            except queue.Empty:
                break
            if ev[0] == "cap_frame":
                _k, sid, counter, _tick, w, h, rgb = ev
                self.latest[sid] = (counter, w, h, rgb)
                self.fresh.add(sid)
                changed.add(sid)
            elif ev[0] == "cap_persist":
                self._remember_ip(ev[1])
        self.core.tick(time.monotonic())
        try:
            while True:
                self.log_result = self._log_q.get_nowait()
                self.log_busy = False
        except queue.Empty:
            pass
        return changed

    def _remember_ip(self, ip):
        if ip and ip != self.settings.get("capture_last_ip"):
            self.settings["capture_last_ip"] = ip
            self.persisted_ip = ip
            try:
                self._save_settings()
            except Exception:
                pass

    # -- status ------------------------------------------------------

    def status(self, now=None):
        now = time.monotonic() if now is None else now
        snap = self.core.snapshot()
        recv = snap["received"]
        self._samples.append((now, dict(recv)))
        fps = {0: 0.0, 1: 0.0}
        old = None
        for t, r in self._samples:
            if now - t >= 1.5:
                old = (t, r)
        if old is None and len(self._samples) > 1:
            old = self._samples[0]
        if old is not None and now - old[0] > 0.2:
            for sid in (0, 1):
                fps[sid] = max(0.0, (recv.get(sid, 0) - old[1].get(sid, 0))
                               / (now - old[0]))
        mapped = _STATE_MAP.get(snap["state"], wtheme.IDLE)
        dropped = sum(snap["dropped"].values())
        rung = None
        q = snap.get("quality", {}).get(0)
        if q is not None:
            rung = wcapture.rung_for_quality(q)
        return {
            "state": mapped,
            "state_label": wtheme.state_label(mapped),
            "plain": PLAIN_STATE.get(mapped, mapped),
            "detail": snap["detail"],
            "peer": snap["peer"],
            "fps_top": fps[0], "fps_bottom": fps[1],
            "kbps": snap["bytes_per_s"] * 8.0 / 1000.0,
            "dropped": dropped,
            "corrupt": snap["corrupt"],
            "skipped": snap["display_dropped"],
            "decode_failed": snap["decode_failed"],
            "resolution": snap["resolution"],
            "rung": rung,
            "decoder": snap["decoder"],
            "recording": self.record_started is not None,
            "record_seconds": (0 if self.record_started is None
                               else now - self.record_started),
            "record_dropped": (self._worker.dropped if self._worker else 0),
            "obs": self.hub is not None,
        }

    @staticmethod
    def status_line(st):
        parts = ["Top %.0f fps" % st["fps_top"],
                 "Bottom %.0f fps" % st["fps_bottom"],
                 "%d kbps" % round(st["kbps"]),
                 "dropped %d" % st["dropped"]]
        if st["corrupt"]:
            parts.append("corrupt %d" % st["corrupt"])
        if st["skipped"]:
            parts.append("skipped on PC %d" % st["skipped"])
        if st["rung"]:
            parts.append("quality %s" % (
                st["rung"] if isinstance(st["rung"], str)
                else " ".join(str(x) for x in st["rung"])))
        parts.append("decoder %s" % st["decoder"])
        return "  \u00b7  ".join(parts)

    # -- screenshots / recording --------------------------------------

    def screenshot(self):
        """Save the newest frame of each screen as PNG. Returns the
        paths; raises RuntimeError (plain text) when nothing arrived."""
        if not self.latest:
            raise RuntimeError("No picture yet - connect to your 3DS first.")
        folder = self.ensure_folder()
        stamp = time.strftime("3dscap-%Y%m%d-%H%M%S")
        paths = []
        for sid, (_c, w, h, rgb) in sorted(self.latest.items()):
            name = "top" if sid == 0 else "bottom"
            path = os.path.join(folder, "%s-%s.png" % (stamp, name))
            n = 1
            while os.path.exists(path):
                n += 1
                path = os.path.join(folder, "%s-%s-%d.png"
                                    % (stamp, name, n))
            with open(path, "wb") as fh:
                fh.write(png_bytes(rgb, w, h))
            paths.append(path)
        self.note("Saved %d screenshot(s) in %s" % (len(paths), folder))
        return paths

    def recording(self):
        return self.record_started is not None

    def record_toggle(self):
        """Start or stop recording. Returns ("started", prefix) or
        ("stopped", [paths]). Raises RuntimeError in plain words."""
        if self._worker is None:
            if viewer_extras is None:
                raise RuntimeError("The recorder (spike2-full/viewer_"
                                   "extras.py) was not found next to The "
                                   "Witness, so recording is unavailable.")
            folder = self.ensure_folder()
            prefix = os.path.join(folder, time.strftime("3dscap-%Y%m%d-%H%M%S"))
            self._worker = _RecordWorker(
                viewer_extras.Recorder(prefix, fps=30))
            self.record_started = time.monotonic()
            self.note("Recording to %s-*.avi" % prefix)
            return "started", prefix
        worker, self._worker = self._worker, None
        self.record_started = None
        paths = worker.finish()
        self.record_paths = list(paths)
        if worker.error:
            self.note("Recording problem: %s" % worker.error)
        elif paths:
            self.note("Saved %s" % ", ".join(paths))
        else:
            self.note("Recording stopped (no pictures arrived).")
        return "stopped", list(paths)

    def set_obs(self, on):
        if on and self.hub is None:
            if viewer_extras is None:
                raise RuntimeError("The OBS feed (spike2-full/viewer_"
                                   "extras.py) was not found.")
            try:
                self.hub = viewer_extras.MjpegHub("127.0.0.1", OBS_PORT)
            except OSError as exc:
                raise RuntimeError("Couldn't open the OBS feed on port %d "
                                   "(%s)." % (OBS_PORT, exc)) from exc
            self.note("OBS: add Browser Source http://127.0.0.1:%d/obs/top"
                      % OBS_PORT)
        elif not on and self.hub is not None:
            hub, self.hub = self.hub, None
            hub.close()

    def open_folder(self):
        return open_in_file_manager(self.ensure_folder())

    # -- capture.log ---------------------------------------------------

    def load_log(self, path):
        """Read + parse a capture.log on a worker thread; the result
        shows up in self.log_result on a later pump()."""
        self.log_busy = True
        self.log_result = None

        def work():
            try:
                with open(path, "r", errors="replace") as fh:
                    text = fh.read()
                res = summarise_log_text(text)
            except OSError as exc:
                res = (False, ["Couldn't read that file: %s" % exc])
            except Exception as exc:
                res = (False, ["Couldn't make sense of that file (%s)."
                               % exc.__class__.__name__])
            self._log_q.put(res)
        threading.Thread(target=work, daemon=True,
                         name="wcapturetab-log").start()


# =====================================================================
# the Tk screen
# =====================================================================

def build_tab(app, parent):
    """Build the 3DS CAPTURE screen into notebook `parent`. `app` is the
    WitnessApp (it provides settings, fonts, palette, _tip). Returns
    the CaptureTab."""
    return CaptureTab(app, parent)


class CaptureTab(object):
    POLL_MS = 40

    def __init__(self, app, notebook):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.app = app
        self.notebook = notebook
        self.root = app.root
        self.fonts = app.fonts
        self.pal = app.palette
        self.ctl = CaptureController(
            app.settings, app.settings["outdir"],
            save_settings=app._save_settings)
        self.frame = ttk.Frame(notebook)
        self.images = {}
        self._painted = {}
        self._status_at = 0.0
        self._alive = True
        self._log_shown = None
        self._build()
        self.ctl.start()
        self._tick()

    # -- construction -------------------------------------------------

    def _build(self):
        tk, ttk, f = self.tk, self.ttk, self.frame
        pal, fonts = self.pal, self.fonts
        self.size_var = tk.StringVar(
            value=self.app.settings.get("capture_size", "auto"))
        self.banner = tk.Label(f, text=wtheme.state_label(wtheme.IDLE),
                               font=fonts["state_word"])
        self.banner.pack(fill="x", pady=(2, 0))
        self.detail_var = tk.StringVar(value="Not connected.")
        ttk.Label(f, textvariable=self.detail_var, style="Dim.TLabel",
                  font=fonts["base"]).pack(fill="x", padx=8, pady=(2, 0))

        # connect row: find / typed address / disconnect
        row = ttk.Frame(f)
        row.pack(fill="x", padx=8, pady=(8, 2))
        self.find_btn = ttk.Button(row, text="Find my 3DS",
                                   style="Accent.TButton",
                                   command=self.on_find)
        self.find_btn.pack(side="left")
        ttk.Label(row, text="  or its address:").pack(side="left")
        self.ip_var = tk.StringVar(
            value=self.app.settings.get("capture_last_ip", ""))
        self.ip_entry = ttk.Entry(row, textvariable=self.ip_var, width=18)
        self.ip_entry.pack(side="left", padx=4)
        self.ip_entry.bind("<Return>", lambda _e: self.on_connect())
        self.connect_btn = ttk.Button(row, text="Connect",
                                      command=self.on_connect)
        self.connect_btn.pack(side="left")
        self.disconnect_btn = ttk.Button(row, text="Stop / Disconnect",
                                         command=self.on_disconnect)
        self.disconnect_btn.pack(side="left", padx=(12, 0))

        # the two screens
        self.views = ttk.Frame(f)
        self.views.pack(fill="both", expand=True, padx=8, pady=6)
        self.views.bind("<Configure>", lambda _e: self._relayout())
        self.cards, self.pics, self.titles = {}, {}, {}
        for sid in (0, 1):
            card = ttk.Frame(self.views, style="Card.TFrame",
                             padding=wtheme.PAD_M)
            title = ttk.Label(card, text=SCREEN_TITLES[sid],
                              style="CardDim.TLabel",
                              font=fonts["small_bold"])
            title.pack(anchor="w")
            pic = tk.Label(card, bg=pal["feed_bg"], fg=pal["dim"],
                           font=fonts["base"],
                           text="Waiting for your 3DS...",
                           width=40 if sid == 0 else 32, height=10)
            pic.pack(pady=(4, 0))
            self.cards[sid], self.pics[sid], self.titles[sid] = (
                card, pic, title)
        self._layout = None
        self._relayout()

        self.status_var = tk.StringVar(value="")
        ttk.Label(f, textvariable=self.status_var, style="Dim.TLabel",
                  font=fonts["base"]).pack(fill="x", padx=8)

        # actions
        act = ttk.Frame(f)
        act.pack(fill="x", padx=8, pady=(6, 2))
        self.shot_btn = ttk.Button(act, text="Screenshot",
                                   command=self.on_screenshot)
        self.shot_btn.pack(side="left")
        self.rec_btn = ttk.Button(act, text="\u25cf Record",
                                  command=self.on_record)
        self.rec_btn.pack(side="left", padx=6)
        self.open_btn = ttk.Button(act, text="Open recordings folder",
                                   command=self.on_open_folder)
        self.open_btn.pack(side="left")
        self.log_btn = ttk.Button(act, text="Load capture.log...",
                                  command=self.on_load_log)
        self.log_btn.pack(side="left", padx=6)
        ttk.Label(act, text="Size:").pack(side="left", padx=(12, 2))
        size = ttk.Combobox(act, textvariable=self.size_var, width=6,
                            values=["auto", "1x", "2x"], state="readonly")
        size.pack(side="left")
        size.bind("<<ComboboxSelected>>", self.on_size)
        self.obs_var = tk.BooleanVar(
            value=bool(self.app.settings.get("capture_obs")))
        self.obs_chk = ttk.Checkbutton(act, text="Share with OBS",
                                       variable=self.obs_var,
                                       command=self.on_obs)
        self.obs_chk.pack(side="left", padx=12)

        self.note_var = tk.StringVar(value="")
        ttk.Label(f, textvariable=self.note_var, style="Dim.TLabel",
                  font=fonts["base"], wraplength=1000).pack(
                      fill="x", padx=8, pady=(2, 0))

        # capture.log summary
        ttk.Label(f, text="WHAT THE 3DS MODULE DID (capture.log)",
                  style="Dim.TLabel", font=fonts["small_bold"]).pack(
                      anchor="w", padx=8, pady=(8, 0))
        box = ttk.Frame(f)
        box.pack(fill="x", padx=8, pady=(2, 8))
        self.summary = tk.Text(
            box, height=7, wrap="word", bg=pal["feed_bg"],
            fg=pal["feed_fg"], font=fonts["base"], relief="flat",
            highlightthickness=0, state="disabled")
        sb = ttk.Scrollbar(box, orient="vertical",
                           command=self.summary.yview)
        self.summary.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.summary.pack(side="left", fill="x", expand=True)
        self._set_summary(
            ["Load the capture.log from the 3ds-capture folder on your "
             "SD card and it is explained here in plain words."])

        tip = self.app._tip
        for widget, name in ((self.find_btn, "capture_find"),
                             (self.ip_entry, "capture_ip"),
                             (self.connect_btn, "capture_connect"),
                             (self.disconnect_btn, "capture_disconnect"),
                             (self.shot_btn, "capture_screenshot"),
                             (self.rec_btn, "capture_record"),
                             (self.open_btn, "capture_folder"),
                             (self.log_btn, "capture_log"),
                             (self.obs_chk, "capture_obs"),
                             (self.banner, "capture_state")):
            tip(widget, name)

    # -- layout / painting ----------------------------------------------

    def _scale(self):
        choice = self.size_var.get()
        if choice in ("1x", "2x"):
            return int(choice[0])
        try:
            avail = self.views.winfo_width()
        except Exception:
            avail = 0
        return 2 if avail >= 2 * (400 + 320) + 80 else 1

    def _relayout(self):
        scale = self._scale()
        side = self.views.winfo_width() >= scale * (400 + 320) + 80
        mode = (scale, side)
        if mode == self._layout:
            return
        self._layout = mode
        for sid in (0, 1):
            self.cards[sid].grid_forget()
        if side:
            self.cards[0].grid(row=0, column=0, padx=(0, 6), sticky="n")
            self.cards[1].grid(row=0, column=1, sticky="n")
        else:
            self.cards[0].grid(row=0, column=0, sticky="n")
            self.cards[1].grid(row=1, column=0, pady=(6, 0), sticky="n")
        self._painted.clear()          # repaint at the new size
        for sid in self.ctl.latest:
            self.ctl.fresh.add(sid)

    def _paint(self, sid):
        entry = self.ctl.latest.get(sid)
        if entry is None:
            return
        counter, w, h, rgb = entry
        scale = self._scale()
        key = (counter, scale)
        if self._painted.get(sid) == key:
            return
        ppm = b"P6\n%d %d\n255\n" % (w, h) + rgb
        img = self.tk.PhotoImage(data=ppm)
        if scale > 1:
            img = img.zoom(scale, scale)
        self.images[sid] = img                       # keep a reference
        self.pics[sid].configure(image=img, text="", width=0, height=0)
        self._painted[sid] = key
        res = self.ctl.core.resolution.get(sid)
        self.titles[sid].configure(
            text=res or "%s %dx%d" % (SCREEN_TITLES[sid], w, h))

    def _visible(self):
        try:
            return self.notebook.select() == str(self.frame)
        except Exception:
            return True

    # -- the poll loop ---------------------------------------------------

    def _tick(self):
        if not self._alive:
            return
        try:
            self.ctl.pump()
            if self._visible():
                for sid in sorted(self.ctl.fresh):
                    self._paint(sid)
                self.ctl.fresh.clear()
            now = time.monotonic()
            if now - self._status_at >= 0.5:
                self._status_at = now
                self._refresh_status(now)
            if self.ctl.log_result is not None \
                    and self.ctl.log_result is not self._log_shown:
                self._log_shown = self.ctl.log_result
                ok, lines = self._log_shown
                self._set_summary(lines)
                self.note_var.set("Read the capture.log." if ok else
                                  "That file couldn't be read as a capture log.")
        finally:
            self.root.after(self.POLL_MS, self._tick)

    def _refresh_status(self, now):
        st = self.ctl.status(now)
        bg, fg, _glyph = wtheme.STATE_TABLE[st["state"]]
        self.banner.configure(text="%s  \u2014  %s" % (st["state_label"],
                                                       st["plain"]),
                              bg=bg, fg=fg)
        self.detail_var.set(st["detail"] + (
            "  (%s)" % st["peer"] if st["peer"] and st["state"] ==
            wtheme.WORKING else ""))
        self.status_var.set(self.ctl.status_line(st)
                            if st["state"] in (wtheme.WORKING, wtheme.STALE)
                            else "")
        if st["recording"]:
            self.rec_btn.configure(
                text="\u25a0 Stop recording (%d:%02d)" % (
                    st["record_seconds"] // 60, st["record_seconds"] % 60))
        else:
            self.rec_btn.configure(text="\u25cf Record")
        busy = st["state"] in (wtheme.WORKING, wtheme.LOADING, wtheme.STALE)
        self.disconnect_btn.configure(
            state="normal" if busy else "disabled")
        if self.ctl.last_note and self.ctl.last_note != self.note_var.get() \
                and self.ctl.log_result is None:
            self.note_var.set(self.ctl.last_note)
        elif self.ctl.last_note and self.ctl.log_result is not None \
                and self.ctl.notes and self.ctl.notes[-1] != \
                getattr(self, "_last_seen_note", None):
            self.note_var.set(self.ctl.last_note)
        self._last_seen_note = self.ctl.notes[-1] if self.ctl.notes else None
        if self.ctl.persisted_ip:
            self.ip_var.set(self.ctl.persisted_ip)

    def _set_summary(self, lines):
        t = self.summary
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.insert("1.0", "\n".join(lines))
        t.configure(state="disabled")

    def _say(self, text):
        self.ctl.note(text)
        self.note_var.set(text)

    def _fail(self, text):
        self.ctl.note(text)
        self.note_var.set(text)
        wdialogs = getattr(self.app, "wdialogs", None)
        if wdialogs is not None:
            try:
                wdialogs.show_error(self.root, "3DS Capture", text)
                return
            except Exception:
                pass
        from tkinter import messagebox
        messagebox.showwarning("3DS Capture", text)

    # -- button handlers -------------------------------------------------

    def on_find(self):
        self.ctl.connect_auto()
        self.note_var.set(self.ctl.last_note)

    def on_connect(self):
        try:
            self.ctl.connect_manual(self.ip_var.get())
        except ValueError as exc:
            self._fail(str(exc))
            return
        self.note_var.set(self.ctl.last_note)

    def on_disconnect(self):
        self.ctl.disconnect()
        self.note_var.set(self.ctl.last_note)

    def on_screenshot(self):
        try:
            self.ctl.screenshot()
        except (RuntimeError, OSError) as exc:
            self._fail(str(exc))
            return
        self.note_var.set(self.ctl.last_note)

    def on_record(self):
        try:
            self.ctl.record_toggle()
        except (RuntimeError, OSError) as exc:
            self._fail(str(exc))
            return
        self.note_var.set(self.ctl.last_note)
        self._refresh_status(time.monotonic())     # label now, not in 0.5 s

    def on_open_folder(self):
        if not self.ctl.open_folder():
            self._say("Couldn't open the folder; it is %s" % self.ctl.folder)

    def on_load_log(self):
        from tkinter import filedialog
        start = self.ctl.folder if os.path.isdir(self.ctl.folder) \
            else self.ctl.outdir
        path = filedialog.askopenfilename(
            title="Pick a capture.log from your 3DS's SD card",
            initialdir=start,
            filetypes=[("Capture log", "capture.log *.log *.txt"),
                       ("All files", "*.*")])
        if path:
            self.load_log(path)

    def load_log(self, path):
        self._say("Reading %s ..." % path)
        self.ctl.load_log(path)

    def on_size(self, _event=None):
        self.app.settings["capture_size"] = self.size_var.get()
        self.app._save_settings()
        self._layout = None
        self._relayout()

    def on_obs(self):
        try:
            self.ctl.set_obs(bool(self.obs_var.get()))
        except RuntimeError as exc:
            self.obs_var.set(False)
            self._fail(str(exc))
            return
        self.app.settings["capture_obs"] = bool(self.obs_var.get())
        self.app._save_settings()
        if self.ctl.last_note:
            self.note_var.set(self.ctl.last_note)

    # -- shutdown --------------------------------------------------------

    def close(self):
        self._alive = False
        try:
            self.ctl.stop()
        except Exception:
            pass
