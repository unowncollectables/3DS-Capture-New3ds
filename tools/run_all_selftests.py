#!/usr/bin/env python3
"""Run every self-test in the repository and print one summary table.

    python tools/run_all_selftests.py            # PC-side tests
    python tools/run_all_selftests.py --console  # + build the console
                                                 #   trees and gate the CXIs
    python tools/run_all_selftests.py -k triage  # only tests matching

A step whose prerequisite is missing (no C compiler / libjpeg headers,
no Pillow, no devkitPro) is reported as SKIP with the reason, never as
a failure. Exit 0 iff nothing FAILed. Nothing here touches a console,
the network beyond 127.0.0.1, or anything outside the repo tree
(build outputs and selftest artifacts are gitignored).
"""
import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable


def have_pillow():
    return importlib.util.find_spec("PIL") is not None


def have_host_cc_jpeg():
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if not cc:
        return "no C compiler"
    for d in ("/usr/include", "/usr/local/include", "/opt/homebrew/include"):
        if os.path.exists(os.path.join(d, "jpeglib.h")):
            return None
    return "no jpeglib.h (install libjpeg-turbo dev headers)"


def gui_runner():
    """(prefix, skip_reason) for the Tk smoke test: a real display, or
    xvfb-run on a headless Linux box; skipped when Tk is missing."""
    try:
        import tkinter  # noqa: F401
    except ImportError:
        return None, "tkinter not installed"
    if os.name == "nt" or sys.platform == "darwin" or os.environ.get("DISPLAY"):
        return [], None
    xvfb = shutil.which("xvfb-run")
    if xvfb:
        return [xvfb, "-a"], None
    return None, "no display and no xvfb-run"


def devkitpro():
    dkp = os.environ.get("DEVKITPRO", "/opt/devkitpro")
    if not os.path.isdir(os.path.join(dkp, "devkitARM")):
        return "devkitARM not found (set DEVKITPRO)"
    if not (shutil.which("makerom") or
            os.path.exists(os.path.join(dkp, "tools", "bin", "makerom"))):
        return "makerom not found (see BUILDING.md, toolchain setup)"
    return None


def steps(console):
    S = []

    def add(name, cmd, cwd=ROOT, needs=None, timeout=300):
        S.append((name, cmd, cwd, needs, timeout))

    pillow = None if have_pillow() else "Pillow not installed"
    host = have_host_cc_jpeg()
    add("ruff (lint)", ["ruff", "check", "."],
        needs=None if shutil.which("ruff") else "ruff not installed")
    add("compileall", [PY, "-m", "compileall", "-q", "tools", "witness",
                       "spike", "spike2-bottom", "spike2-disc",
                       "spike2-full"])
    add("module-stream hosttest (C)",
        ["make", "-s", "-C", "module-stream/hosttest", "test"], needs=host)
    add("stream-ext.rsf == stream.rsf + opt-in grants",
        [PY, "module-stream/check_rsf_diff.py"])
    add("every thread priority allowed by the exheader Priority",
        [PY, "module-stream/check_thread_prios.py"])
    add("module never hooks GSP vblank/interrupt events",
        [PY, "module-stream/check_no_gsp_events.py"])
    add("config-examples use real config keys",
        [PY, "module-stream/check_config_examples.py"])
    add("parse_capture_log --selftest",
        [PY, "tools/parse_capture_log.py", "--selftest"])
    add("verify_package --selftest",
        [PY, "tools/verify_package.py", "--selftest"])
    add("verify_package2 --selftest",
        [PY, "tools/verify_package2.py", "--selftest"])
    add("probe-2 fixtures up to date",
        [PY, "tools/fixtures/generate_probe2_logs.py", "--check"])
    add("selftest_session_triage",
        [PY, "tools/selftest_session_triage.py"])
    add("console_simulator (v1) --selftest",
        [PY, "tools/console_simulator.py", "--selftest"])
    add("jpeg_enc helper build", ["make", "-s", "-C", "tools", "jpeg_enc"],
        needs=host)
    add("selftest_simulator (v2 + reference parser)",
        [PY, "tools/selftest_simulator.py"], needs=pillow)
    add("e2e simulator -> Witness capture",
        [PY, "tools/e2e_witness.py"], needs=pillow)
    add("witness app --selftest (incl. 3DS CAPTURE screen)",
        [PY, "witness/witness.py", "--selftest"])
    for tree in ("spike", "spike2-disc", "spike2-bottom", "spike2-full"):
        add("%s pc_viewer --selftest" % tree,
            [PY, os.path.join(tree, "pc_viewer.py"), "--selftest"],
            needs=pillow if tree == "spike2-full" else None)
    gui = gui_runner()
    add("viewer GUI smoke (keys, recording, settings, OBS mode)",
        (gui[0] if gui[0] else []) + [PY, "tools/viewer_gui_smoke.py"],
        needs=pillow or gui[1], timeout=180)
    add("witness 3DS CAPTURE screen UI smoke (real window)",
        (gui[0] if gui[0] else []) + [PY, "tools/witness_capture_ui_smoke.py"],
        needs=pillow or gui[1], timeout=180)
    if console:
        dkp = devkitpro()
        for tree in ("module-stream", "module-probe", "module-probe2",
                     "launcher"):
            add("console build: %s" % tree,
                ["sh", os.path.join(tree, "build.sh")], needs=dkp,
                timeout=900)
        import tempfile
        add("SD package (stage + zip + verify_package2)",
            [PY, "tools/make_sdpackage.py", "--no-build", "--out",
             os.path.join(tempfile.gettempdir(), "3dscap-sdpackage-selftest")])
        add("verify_cxi probe.cxi (...caa01)",
            [PY, "module-stream/verify_cxi.py", "module-probe/probe.cxi",
             "--expect-program-id", "00040130000caa01"], needs=dkp)
    return S


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--console", action="store_true",
                    help="also build the console trees (needs devkitPro "
                         "+ makerom)")
    ap.add_argument("-k", metavar="TEXT",
                    help="only run steps whose name contains TEXT")
    ap.add_argument("-v", "--verbose", action="store_true",
                    help="print every step's full output")
    args = ap.parse_args(argv)
    rows, failed = [], 0
    for name, cmd, cwd, needs, timeout in steps(args.console):
        if args.k and args.k.lower() not in name.lower():
            continue
        if needs:
            rows.append(("SKIP", name, needs, 0.0))
            continue
        t0 = time.time()
        try:
            p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                               timeout=timeout)
            ok, out = p.returncode == 0, p.stdout + p.stderr
        except subprocess.TimeoutExpired:
            ok, out = False, "timed out after %ds" % timeout
        except FileNotFoundError as exc:
            ok, out = False, str(exc)
        dt = time.time() - t0
        lines = [ln for ln in out.strip().splitlines() if ln.strip()]
        last = lines[-1] if lines else ""
        rows.append(("PASS" if ok else "FAIL", name, last[:110], dt))
        if not ok:
            failed += 1
        if args.verbose or not ok:
            print("---- %s (%s)\n%s" % (name, "ok" if ok else "FAILED",
                                       out.rstrip()))
    print()
    for status, name, detail, dt in rows:
        print("%-4s %-44s %5.1fs  %s" % (status, name, dt, detail))
    n = {s: sum(1 for r in rows if r[0] == s) for s in ("PASS", "FAIL",
                                                         "SKIP")}
    print("\n%d passed, %d failed, %d skipped"
          % (n["PASS"], n["FAIL"], n["SKIP"]))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
