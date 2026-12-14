#!/usr/bin/env python3
"""witness_capture_ui_smoke.py -- drive the real Witness window's
3DS CAPTURE screen against the console simulator (review: Witness
integration). Needs Tk and a display: run under xvfb-run on a
headless Linux box; run_all_selftests.py skips it when neither
exists. Uses a temp settings file, a temp captures folder and
nothing outside the temp dirs -- the real settings.json is never
touched.

Checks: the tab exists and is in the notebook; Connect -> both
screens painted; the window keeps responding while frames stream
(no UI gap over 0.3 s); Screenshot, Record start/stop, Open folder,
Load capture.log, Disconnect all work from the buttons' own
handlers; the remembered address lands in the settings.

    python tools/witness_capture_ui_smoke.py [--shot out.png]
Exit 0 = PASS.
"""
import argparse
import os
import socket
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WITNESS = os.path.join(ROOT, "witness")
sys.path.insert(0, WITNESS)


def free_port(kind=socket.SOCK_STREAM):
    s = socket.socket(socket.AF_INET, kind)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--shot", help="save a screenshot of the window here")
    args = ap.parse_args(argv)
    import tkinter as tk

    import wcapturetab
    import wsettings
    import wui

    tmp = tempfile.mkdtemp(prefix="witness-ui-smoke-")
    wsettings.SETTINGS_PATH = os.path.join(tmp, "settings.json")
    port, dport = free_port(), free_port(socket.SOCK_DGRAM)
    sim = subprocess.Popen(
        [sys.executable, "-u", os.path.join(ROOT, "tools",
                                            "console_simulator2.py"),
         "--host", "127.0.0.1", "--port", str(port),
         "--discovery-port", str(dport), "--fps", "30",
         "--bottom-fps", "30"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    errors = []

    def check(name, ok, detail=""):
        print("%s %s%s" % ("PASS" if ok else "FAIL", name,
                           " -- " + str(detail) if detail and not ok else ""))
        if not ok:
            errors.append(name)

    root = None
    try:
        for line in sim.stdout:
            if "data listening" in line:
                break
        settings = dict(wsettings.DEFAULTS)
        settings.update(outdir=tmp, port=free_port(socket.SOCK_DGRAM),
                        tray_icon=False, sound_cues=False,
                        capture_port=port)
        wui._set_palette("dark", "normal")
        root = tk.Tk()
        root.geometry("1180x900+0+0")
        wui.apply_theme(root)
        app = wui.WitnessApp(root, settings)
        tab = app.capture
        check("3DS CAPTURE tab is built", tab is not None)
        names = [app.notebook.tab(i, "text")
                 for i in range(app.notebook.index("end"))]
        check("tab order LIVE..BUILDS, 3DS CAPTURE, SETTINGS, HELP",
              names == ["LIVE", "SESSIONS", "BUILDS", "3DS CAPTURE",
                        "SETTINGS", "HELP"], names)
        app._select_tab(3)
        root.update()
        check("Ctrl+4 selects it", app.notebook.select()
              == str(tab.frame))
        opened = []
        wcapturetab.open_in_file_manager = lambda p: opened.append(p) or True

        # keep the window alive and time every loop gap
        def spin(seconds, until=None):
            worst, last = 0.0, time.monotonic()
            end = last + seconds
            while time.monotonic() < end:
                root.update()
                now = time.monotonic()
                worst = max(worst, now - last)
                last = now
                if until and until():
                    break
                time.sleep(0.01)
            return worst

        spin(0.3)
        check("starts idle: banner says IDLE / Not connected",
              "IDLE" in tab.banner.cget("text"))
        tab.ip_var.set("127.0.0.1")
        tab.on_connect()
        worst = spin(20, lambda: len(tab.images) == 2)
        check("Connect: both screens painted",
              set(tab.images) == {0, 1}, list(tab.images))
        worst = max(worst, spin(2.5))
        check("window stays responsive while streaming (max gap < 0.3 s)",
              worst < 0.3, "%.3f s" % worst)
        check("banner says WORKING", "WORKING" in tab.banner.cget("text"),
              tab.banner.cget("text"))
        check("status line shows fps / kbps / dropped",
              "fps" in tab.status_var.get() and "kbps" in
              tab.status_var.get() and "dropped" in tab.status_var.get(),
              tab.status_var.get())
        check("picture is drawn at native size (top 400x240)",
              tab.images[0].width() in (400, 800)
              and tab.images[0].height() in (240, 480))
        check("address remembered in settings",
              settings["capture_last_ip"] == "127.0.0.1")
        if args.shot:
            try:
                from PIL import ImageGrab
                ImageGrab.grab(xdisplay=os.environ.get("DISPLAY")).save(
                    args.shot)
            except Exception as exc:
                print("note: no screenshot (%s)" % exc)

        tab.on_screenshot()
        shots = [f for f in os.listdir(tab.ctl.folder)
                 if f.endswith(".png")]
        check("Screenshot button saves 2 PNGs", len(shots) == 2, shots)
        tab.on_record()
        spin(0.4)
        check("Record button shows the stop label",
              "Stop recording" in tab.rec_btn.cget("text"),
              tab.rec_btn.cget("text"))
        spin(1.0)
        tab.on_record()
        avis = [f for f in os.listdir(tab.ctl.folder) if f.endswith(".avi")]
        check("Record stop leaves 2 .avi files", len(avis) == 2, avis)
        check("Record button label back to normal",
              tab.rec_btn.cget("text") == "\u25cf Record")
        tab.on_open_folder()
        check("Open recordings folder asks the OS to open the folder",
              opened == [tab.ctl.folder], opened)

        logp = os.path.join(tmp, "capture.log")
        with open(logp, "w") as fh:
            fh.write(wcapturetab.parse_capture_log.SELFTEST_LOG)
        tab.load_log(logp)
        spin(5, lambda: "CPU" in tab.summary.get("1.0", "end"))
        check("Load capture.log shows the plain summary in the screen",
              "CPU" in tab.summary.get("1.0", "end"))

        tab.on_disconnect()
        spin(3, lambda: "IDLE" in tab.banner.cget("text"))
        check("Stop / Disconnect returns the banner to IDLE",
              "IDLE" in tab.banner.cget("text"), tab.banner.cget("text"))
        check("Disconnect button greys out when not connected",
              str(tab.disconnect_btn.cget("state")) == "disabled")
        tab.ip_var.set("nonsense")
        shown = []
        tab._fail = lambda text: shown.append(text)
        tab.on_connect()
        check("typing a bad address shows a plain message",
              shown and "IPv4" in shown[0], shown)
        check("Settings tab carries the 3DS Capture section",
              all(k in app._set_vars for k in (
                  "capture_port", "capture_autoconnect", "capture_size")))
        app._on_close()
        root = None
    finally:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
        sim.terminate()
        try:
            sim.wait(timeout=5)
        except subprocess.TimeoutExpired:
            sim.kill()
    print("%s witness 3DS CAPTURE screen UI smoke"
          % ("FAIL" if errors else "PASS"))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
