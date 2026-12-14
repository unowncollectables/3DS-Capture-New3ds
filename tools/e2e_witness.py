#!/usr/bin/env python3
"""End-to-end check: console_simulator2.py -> Witness capture core.

Starts the simulator on free local ports, connects the Witness
CaptureCore (witness/wcapture.py, headless -- no UI) to it, and checks
that a whole session works: both screens arrive and decode, no corrupt
frames, counters gap-free, and the session ends cleanly on the
simulator's STREAM_END (sent after --frames N, as the console module
does on a clean stop). Runs once at full res and once at half res.

    python tools/e2e_witness.py          exit 0 = PASS, 1 = FAIL
Needs Pillow (the Witness decode path).
"""
import os
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "witness"))


def free_port(kind=socket.SOCK_STREAM):
    s = socket.socket(socket.AF_INET, kind)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def run_session(half, frames=60, timeout=25.0, extra=(), tag=None):
    import wcapture
    port, dport = free_port(), free_port(socket.SOCK_DGRAM)
    cmd = [sys.executable, "-u", os.path.join(HERE, "console_simulator2.py"),
           "--host", "127.0.0.1", "--port", str(port),
           "--discovery-port", str(dport), "--frames", str(frames)]
    if half:
        cmd.append("--half-res")
    cmd += list(extra)
    sim = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True)
    errors, states = [], []
    out_lines, drain = [], threading.Thread(target=lambda: None)
    frames_seen = {0: 0, 1: 0}
    core = None
    try:
        # Wait for the listener by reading the simulator's own log (a
        # probe connection would use up its one --frames session).
        out_lines = []
        for line in sim.stdout:
            out_lines.append(line)
            if "data listening" in line:
                break
        drain = threading.Thread(
            target=lambda: out_lines.extend(sim.stdout), daemon=True)
        drain.start()
        core = wcapture.CaptureCore(data_port=port)
        core.start()
        core.connect_manual("127.0.0.1")
        end = time.time() + timeout
        ended = False
        while time.time() < end:
            try:
                ev = core.events.get(timeout=0.2)
            except queue.Empty:
                ev = None
            core.tick(time.monotonic())
            if not ev:
                if ended:
                    break
                continue
            if ev[0] == "cap_frame":
                frames_seen[ev[1]] += 1
            elif ev[0] == "cap_state":
                states.append((ev[1], ev[2]))
                if frames_seen[0] and ev[1] != wcapture.ST_STREAMING:
                    ended = True
        snap = core.snapshot()
    finally:
        if core is not None:
            core.stop()
        sim.terminate()
        try:
            sim.wait(timeout=5)
        except subprocess.TimeoutExpired:
            sim.kill()
            sim.wait()
        drain.join(timeout=2)
        out = "".join(out_lines)
    tag = tag or ("half" if half else "full")
    if not (frames_seen[0] and frames_seen[1]):
        errors.append("%s: frames per screen %s" % (tag, frames_seen))
    if snap["corrupt"] or snap["decode_failed"]:
        errors.append("%s: corrupt=%d decode_failed=%d"
                      % (tag, snap["corrupt"], snap["decode_failed"]))
    if any(snap["dropped"].values()):
        errors.append("%s: counter gaps %s" % (tag, snap["dropped"]))
    for sid, h in snap["half_res"].items():
        if frames_seen[sid] and bool(h) != half:
            errors.append("%s: screen %d half_res=%s (resolution %s)"
                          % (tag, sid, h, snap["resolution"][sid]))
    if "STREAM_END" not in out:
        errors.append("%s: simulator did not report STREAM_END" % tag)
    if not any(s != wcapture.ST_STREAMING for s, _ in states[1:]):
        errors.append("%s: session never left WORKING after STREAM_END "
                      "(states %s)" % (tag, states))
    summary = ("%s: top=%d bottom=%d final=%s"
               % (tag, frames_seen[0], frames_seen[1], snap["state"]))
    return errors, summary


def main():
    os.chdir(tempfile.mkdtemp(prefix="e2e-witness-"))  # state files
    errors, lines = [], []
    for half in (False, True):
        e, s = run_session(half)
        errors += e
        lines.append(s)
    # Hardware round 2: screens=both at the floor rung R5 (bottom 0 fps
    # by PROTOCOL) with bottom_floor_fps=2 -- the bottom must still
    # reach Witness (Nate's step 15 showed no bottom screen).
    e, s = run_session(False, frames=40, extra=("--rung", "5", "--bottom-fps", "2"),
                       tag="R5+bottom_floor_fps=2")
    errors += e
    lines.append(s)
    for e in errors:
        print("FAIL " + e)
    print("%s e2e witness<-simulator: %s"
          % ("FAIL" if errors else "PASS", "; ".join(lines)))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
