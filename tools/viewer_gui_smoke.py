#!/usr/bin/env python3
"""viewer_gui_smoke.py -- drive the real Tk viewer window against a local
fake console (review pass 3). Needs Tk and a display: run under
xvfb-run on Linux; run_all_selftests.py skips it when neither exists.

Presses: h (help), l (layout -> side), o (clean mode on/off), r (start
recording), s (screenshot), r (stop), q (quit) -- then checks the
recordings, screenshots and remembered settings. Exit 0 = PASS."""
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIEWER_DIR = os.path.join(ROOT, "spike2-full")
sys.path.insert(0, VIEWER_DIR)
import pc_viewer as pv  # noqa: E402
import viewer_extras as vx  # noqa: E402


def fake_console(srv, seconds):
    c, _ = srv.accept()
    t0, i = time.time(), 0
    try:
        while time.time() - t0 < seconds:
            for sid in (0, 1):
                pl = pv.encode_jpeg(pv.synthetic_rgb(sid, i))
                c.sendall(pv.build_header(sid, i & 0xFFFFFFFF, pl, 1000 + i) + pl)
            i += 1
            time.sleep(1 / 20)
    except OSError:
        pass
    finally:
        c.close()
        srv.close()


def main():
    tmp = tempfile.mkdtemp(prefix="3dscap-gui-")
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    threading.Thread(target=fake_console, args=(srv, 30), daemon=True).start()
    env = dict(os.environ, THREEDSCAP_VIEWER_SETTINGS=os.path.join(tmp, "viewer.json"))
    cmd = [sys.executable, os.path.join(VIEWER_DIR, "pc_viewer.py"), "127.0.0.1",
           "--port", str(port), "--no-probe", "--scale", "1", "--record-dir", tmp,
           "--test-keys", "h,l,o,o,r,s,r,q"]
    p = subprocess.run(cmd, cwd=tmp, env=env, capture_output=True, text=True, timeout=60)
    files = sorted(os.listdir(tmp))
    avis = [f for f in files if f.endswith(".avi")]
    pngs = [f for f in files if f.endswith(".png")]
    st = vx.load_settings(env["THREEDSCAP_VIEWER_SETTINGS"])
    problems = []
    if p.returncode != 0:
        problems.append("exit %d: %s" % (p.returncode, p.stderr.strip()[-300:]))
    if len(avis) != 2:
        problems.append("avis=%s" % avis)
    else:
        for f in avis:
            if not vx.read_avi(os.path.join(tmp, f))[3]:
                problems.append("empty " + f)
    if len(pngs) != 2:
        problems.append("pngs=%s" % pngs)
    if st.get("ip") != "127.0.0.1" or st.get("layout") != "side" or not st.get("geometry"):
        problems.append("settings=%s" % st)
    # OBS mode: borderless fixed window, remembered position reused
    srv2 = socket.socket()
    srv2.bind(("127.0.0.1", 0))
    srv2.listen(1)
    threading.Thread(target=fake_console, args=(srv2, 20), daemon=True).start()
    cmd2 = [sys.executable, os.path.join(VIEWER_DIR, "pc_viewer.py"),
            "--port", str(srv2.getsockname()[1]), "--no-probe", "--obs", "--borderless",
            "--test-keys", "h,l,q"]
    p2 = subprocess.run(cmd2, cwd=tmp, env=env, capture_output=True, text=True, timeout=60)
    st2 = vx.load_settings(env["THREEDSCAP_VIEWER_SETTINGS"])
    if p2.returncode != 0 or "using the last console IP 127.0.0.1" not in p2.stdout:
        problems.append("obs run exit %d: %s %s" % (p2.returncode, p2.stdout[-200:],
                                                   p2.stderr.strip()[-300:]))
    if st2.get("layout") != "stacked":
        problems.append("obs run settings=%s" % st2)
    if problems:
        print("FAIL viewer_gui_smoke: " + "; ".join(problems))
        print(p.stdout[-500:])
        return 1
    print("PASS viewer_gui_smoke: keys h,l,o,o,r,s,r,q -> %d AVIs, %d PNGs, settings %s;"
          " --obs --borderless with the remembered IP, l -> layout %s"
          % (len(avis), len(pngs), {k: st[k] for k in ("ip", "layout", "scale")},
             st2.get("layout")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
