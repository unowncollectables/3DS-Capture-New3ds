"""THE WITNESS selftest -- Part 10: the 3DS CAPTURE screen, headless.

No Tk window is created here. The CaptureController (everything the
screen does) is driven against the repo's console simulator
(tools/console_simulator2.py), a PC-side fake 3DS that speaks the real
WCF2 protocol, over 127.0.0.1: connect, frames on both screens, status
numbers, screenshots, recording, remembered address, disconnect, and
the capture.log reader. The Tk screen itself is exercised by
tools/witness_capture_ui_smoke.py (needs a display or xvfb).

When the repo's tools/ folder or Pillow (the simulator's JPEG
encoder fallback) is missing, the simulator-driven checks are
reported as SKIP, never as failures -- the checks that need neither
still run.
"""

import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import zlib

APP_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(APP_DIR)
SIM = os.path.join(REPO_DIR, "tools", "console_simulator2.py")


def _free_port(kind=socket.SOCK_STREAM):
    s = socket.socket(socket.AF_INET, kind)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _wait(cond, timeout=15.0, step=0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(step)
    return cond()


def _png_size(path):
    with open(path, "rb") as fh:
        d = fh.read()
    if d[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    w, h = struct.unpack(">II", d[16:24])
    # IDAT must inflate to h rows of (1 + 3*w) bytes
    i, idat = 8, b""
    while i < len(d):
        n, tag = struct.unpack(">I4s", d[i:i + 8])
        if tag == b"IDAT":
            idat += d[i + 8:i + 8 + n]
        i += 12 + n
    ok = len(zlib.decompress(idat)) == h * (1 + 3 * w)
    return (w, h) if ok else None


def run(check, skip):
    import wcapturetab
    import wsettings

    # -- pure helpers: need no simulator -----------------------------
    rgb = bytes((x * 5 + y * 3) % 256 for y in range(4) for x in range(6)
                for _c in range(3))
    png = wcapturetab.png_bytes(rgb, 6, 4)
    _tmp = tempfile.mkdtemp(prefix="witness-capture-selftest-")
    _p = os.path.join(_tmp, "t.png")
    with open(_p, "wb") as fh:
        fh.write(png)
    check("capture: stdlib PNG writer makes a valid PNG",
          _png_size(_p) == (6, 4))
    try:
        from PIL import Image
        # Low-contrast variation next to a sharp white vertical stroke.
        pixels = bytes(v for v in (40, 44, 40, 255, 40, 44, 40) for _ in range(3))
        entry = (1, 7, 1, pixels)
        cleaned = wcapturetab.preview_source(entry, "Clean")
        if cleaned is not None:
            check("capture: clean reduces subtle noise and preserves strong edges",
                  cleaned.getpixel((1, 0))[0] < 44 and cleaned.getpixel((3, 0))[0] == 255)
            check("capture: pixel mode preserves the original RGB values",
                  wcapturetab.preview_source(entry, "Pixel").tobytes() == pixels)
        _img = Image.open(_p).convert("RGB")
        check("capture: PNG pixels match what was written (Pillow reads it)",
              _img.tobytes() == rgb)
    except ImportError:
        skip("capture: PNG pixels via Pillow", "Pillow not installed")

    ok, lines = wcapturetab.summarise_log_text("hello\nnot a log\n")
    check("capture: a non-capture file is refused in plain words",
          ok is False and lines and "3DSCAP" in lines[0])
    if wcapturetab.parse_capture_log is not None:
        pcl = wcapturetab.parse_capture_log
        ok, lines = wcapturetab.summarise_log_text(pcl.SELFTEST_LOG)
        text = "\n".join(lines)
        check("capture: capture.log summary is plain English",
              ok and "started" in text and "CPU" in text
              and "dropped" in text, text[:200])
        check("capture: summary flags CPU over budget (fixture max 30%)",
              "over the 25% budget" in text)
    else:
        skip("capture: capture.log summary",
             "tools/parse_capture_log.py not found")

    # controller on a core that is never connected
    settings = dict(wsettings.DEFAULTS)
    settings["capture_port"] = _free_port()
    saved = []
    ctl = wcapturetab.CaptureController(
        settings, _tmp, save_settings=lambda: saved.append(1))
    ctl.start()
    try:
        try:
            ctl.screenshot()
            _shot_refused = False
        except RuntimeError as exc:
            _shot_refused = "connect" in str(exc).lower()
        check("capture: screenshot before any picture says so in words",
              _shot_refused)
        bad = []
        for _addr in ("", "   ", "not-an-ip", "999.1.1.1"):
            try:
                ctl.connect_manual(_addr)
            except ValueError as exc:
                bad.append(str(exc))
        check("capture: empty / malformed addresses refused, plain text",
              len(bad) == 4 and all(b and "Traceback" not in b
                                    for b in bad))
        st = ctl.status()
        check("capture: idle status is IDLE, zero fps",
              st["state"] == "IDLE" and st["fps_top"] == 0.0
              and "Top 0 fps" in ctl.status_line(st))
    finally:
        ctl.stop()

    # -- against the simulator ---------------------------------------
    if not os.path.isfile(SIM):
        skip("capture: simulator checks", "tools/console_simulator2.py "
             "not found next to this copy of The Witness")
        return
    try:
        import PIL  # noqa: F401
    except ImportError:
        skip("capture: simulator checks", "Pillow not installed")
        return
    if wcapturetab.viewer_extras is None:
        skip("capture: simulator checks", "viewer_extras not found")
        return

    port, dport = _free_port(), _free_port(socket.SOCK_DGRAM)
    sim = subprocess.Popen(
        [sys.executable, "-u", SIM, "--host", "127.0.0.1",
         "--port", str(port), "--discovery-port", str(dport),
         "--fps", "30", "--bottom-fps", "30"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    ctl = None
    try:
        for line in sim.stdout:
            if "data listening" in line:
                break
        settings = dict(wsettings.DEFAULTS)
        settings["capture_port"] = port
        saved = []
        outdir = tempfile.mkdtemp(prefix="witness-capture-out-")
        ctl = wcapturetab.CaptureController(
            settings, outdir, save_settings=lambda: saved.append(1))
        ctl.start()
        ctl.connect_manual("127.0.0.1")
        got = set()
        t0 = time.monotonic()
        while time.monotonic() - t0 < 20 and len(got) < 2:
            got |= ctl.pump()
            time.sleep(0.02)
        check("capture: both screens' pictures arrive from the simulator",
              got == {0, 1}, "got=%r" % (got,))
        top, bot = ctl.latest.get(0), ctl.latest.get(1)
        check("capture: top is 400x240 and bottom is 320x240",
              top and bot and top[1:3] == (400, 240)
              and bot[1:3] == (320, 240))

        # let it stream a moment: fps / kbps / drops
        ctl.status()
        t1 = time.monotonic()
        while time.monotonic() - t1 < 2.5:
            ctl.pump()
            time.sleep(0.03)
        st = ctl.status()
        line = ctl.status_line(st)
        check("capture: state WORKING with a peer address",
              st["state"] == "WORKING" and "127.0.0.1" in st["peer"],
              "%s %s" % (st["state"], st["peer"]))
        check("capture: fps and kbps are real numbers",
              st["fps_top"] > 3 and st["fps_bottom"] > 3
              and st["kbps"] > 50, line)
        check("capture: nothing dropped or corrupt on loopback",
              st["dropped"] == 0 and st["corrupt"] == 0
              and st["decode_failed"] == 0, line)
        check("capture: the address is remembered after a valid picture",
              settings["capture_last_ip"] == "127.0.0.1" and saved)

        # the UI-side calls never wait on the network
        t = time.perf_counter()
        for _i in range(200):
            ctl.pump()
            ctl.status()
        check("capture: pump + status are fast (UI never waits)",
              (time.perf_counter() - t) / 200 < 0.005)

        # screenshots
        paths = ctl.screenshot()
        sizes = sorted(_png_size(p) for p in paths)
        check("capture: screenshot saves two real PNGs (top + bottom)",
              len(paths) == 2 and sizes == [(320, 240), (400, 240)]
              and all(p.startswith(ctl.folder) for p in paths), str(sizes))

        # recording on its own thread
        kind, _prefix = ctl.record_toggle()
        check("capture: recording starts", kind == "started"
              and ctl.recording())
        t2 = time.monotonic()
        while time.monotonic() - t2 < 1.5:
            ctl.pump()
            time.sleep(0.03)
        st = ctl.status()
        check("capture: status says recording", st["recording"])
        kind, rec_paths = ctl.record_toggle()
        vx = wcapturetab.viewer_extras
        info = {}
        for p in rec_paths:
            try:
                w, h, _fps, frames = vx.read_avi(p)
                info[os.path.basename(p).split("-")[-1]] = (w, h,
                                                              len(frames))
            except Exception as exc:
                info[p] = repr(exc)
        check("capture: recording stops and leaves two playable .avi files",
              kind == "stopped" and not ctl.recording()
              and len(rec_paths) >= 2
              and all(isinstance(v, tuple) and v[2] > 5
                      for v in info.values()), str(info))

        # capture.log reader on a worker thread
        logp = os.path.join(outdir, "capture.log")
        pcl = wcapturetab.parse_capture_log
        with open(logp, "w") as fh:
            fh.write(pcl.SELFTEST_LOG)
        ctl.load_log(logp)
        check("capture: the log is read off the UI thread (busy flag)",
              ctl.log_busy or ctl.log_result is not None)
        _wait(lambda: (ctl.pump(), ctl.log_result is not None)[1], 10)
        check("capture: Load capture.log yields a plain summary",
              ctl.log_result and ctl.log_result[0]
              and any("CPU" in ln for ln in ctl.log_result[1]))
        ctl.load_log(os.path.join(outdir, "missing.log"))
        _wait(lambda: (ctl.pump(), ctl.log_result is not None)[1], 10)
        check("capture: a missing log file gives a friendly message",
              ctl.log_result and ctl.log_result[0] is False
              and "read" in ctl.log_result[1][0].lower())

        # OBS feed
        obs_ok = True
        try:
            ctl.set_obs(True)
            _wait(lambda: (ctl.pump(), True)[1], 0.5)
            ctl.set_obs(False)
        except RuntimeError:
            obs_ok = False      # port 8090 busy on this machine
        check("capture: OBS feed opens and closes (or says why not)",
              obs_ok or ctl.hub is None)

        # disconnect
        ctl.disconnect()
        _wait(lambda: ctl.status()["state"] == "IDLE", 5)
        st = ctl.status()
        check("capture: Stop / Disconnect returns to IDLE",
              st["state"] == "IDLE", st["state"])
    finally:
        if ctl is not None:
            ctl.stop()
        sim.terminate()
        try:
            sim.wait(timeout=5)
        except subprocess.TimeoutExpired:
            sim.kill()
            sim.wait()
