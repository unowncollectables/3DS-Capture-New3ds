#!/usr/bin/env python3
"""make_sdpackage.py -- assemble the ready-to-test SD package.

Builds (unless --no-build) the streaming module (default + -ext CXI)
and the launcher, stages the SD layout, writes PLACEMENT.txt /
REMOVAL.txt, zips it deterministically and verifies BOTH the staged
folder and the zip with tools/verify_package2.py.

    python3 tools/make_sdpackage.py [--out DIR] [--no-build]
    make sdpackage                      (same, default --out)

Default output: ../3ds-capture-out/ next to the repo checkout
(deliberately not a dist/build/out folder). The zip is never
committed (*.zip is gitignored).

SD layout (all under allowed roots 3ds/, luma/, 3ds-capture/):
    luma/sysmodules/<own module TID>.cxi       default exheader
    3ds-capture/alt/3dscapture-ext.cxi         opt-in -ext exheader
    3ds/3dscapture-launcher/3dscapture-launcher.3dsx
    cias/3dscapture-launcher.cia               same launcher, install with FBI
    3ds-capture/config.txt                     known-safe default
    3ds-capture/config-examples/*.txt + README.md
    3ds-capture/TESTING.txt                    plain-text checklist
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OWN_TID = "00040130000CAA02"
MODULE_DST = "luma/sysmodules/%s.cxi" % OWN_TID
EXT_DST = "3ds-capture/alt/3dscapture-ext.cxi"
LAUNCHER_DST = "3ds/3dscapture-launcher/3dscapture-launcher.3dsx"
CIA_DST = "cias/3dscapture-launcher.cia"   # title 000400000CAA3000
RUNTIME_FILES = ("3ds-capture/capture.log",
                 "3ds-capture/capture-1.log",      # previous run (round 2)
                 "3ds-capture/capture-2.log",      # the run before that
                 "3ds/3dscapture-launcher/launcher.log")
DEFAULT_CONFIG = """# 3DS Capture -- default config (known-safe: synthetic test pattern).
# Ready-made alternatives: 3ds-capture/config-examples/ (see TESTING.txt)
port=39733
fps_cap=30
jpeg_quality=75
screens=top
log=on
discovery=on
"""
FIXED_TIME = (2026, 1, 1, 0, 0, 0)


def run(cmd, cwd=ROOT):
    print("+", " ".join(cmd))
    subprocess.run(cmd, cwd=cwd, check=True)


def git_rev():
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "nogit"


def stage(stage_dir):
    if os.path.isdir(stage_dir):
        shutil.rmtree(stage_dir)
    files = {}

    def put(dst, src=None, data=None):
        path = os.path.join(stage_dir, dst)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if src:
            shutil.copyfile(src, path)
        else:
            with open(path, "wb") as f:
                f.write(data.encode() if isinstance(data, str) else data)
        files[dst] = path

    ms = os.path.join(ROOT, "module-stream")
    put(MODULE_DST, os.path.join(ms, "3dscapture.cxi"))
    put(EXT_DST, os.path.join(ms, "3dscapture-ext.cxi"))
    put(LAUNCHER_DST, os.path.join(ROOT, "launcher", "3dscapture-launcher.3dsx"))
    put(CIA_DST, os.path.join(ROOT, "launcher", "3dscapture-launcher.cia"))
    put("3ds-capture/config.txt", data=DEFAULT_CONFIG)
    ex = os.path.join(ms, "config-examples")
    for name in sorted(os.listdir(ex)):
        if name.endswith((".txt", ".md")):
            put("3ds-capture/config-examples/" + name, os.path.join(ex, name))
    put("3ds-capture/TESTING.txt", os.path.join(ms, "sdpackage", "TESTING.txt"))

    placed = sorted(files)
    with open(os.path.join(stage_dir, "PLACEMENT.txt"), "w") as f:
        f.write("\n".join(placed) + "\n")
    with open(os.path.join(stage_dir, "REMOVAL.txt"), "w") as f:
        for r in RUNTIME_FILES:
            f.write("# extra-allowed: %s\n" % r)
        f.write("\n".join(placed + list(RUNTIME_FILES)) + "\n")
    return placed


def make_zip(stage_dir, zip_path):
    names = []
    for base, _dirs, fnames in os.walk(stage_dir):
        for n in fnames:
            names.append(os.path.relpath(os.path.join(base, n), stage_dir).replace(os.sep, "/"))
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in sorted(names):
            info = zipfile.ZipInfo(rel, FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with open(os.path.join(stage_dir, rel), "rb") as f:
                z.writestr(info, f.read())


def digest(path, algo):
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(os.path.dirname(ROOT), "3ds-capture-out"))
    ap.add_argument("--no-build", action="store_true",
                    help="use the CXIs/3DSX already built in the tree")
    a = ap.parse_args(argv)
    if not a.no_build:
        run(["sh", "module-stream/build.sh"])
        run(["sh", "launcher/build.sh"])
        run(["sh", "launcher/cia/build_cia.sh"])
    for p in ("module-stream/3dscapture.cxi", "module-stream/3dscapture-ext.cxi",
              "launcher/3dscapture-launcher.3dsx",
              "launcher/3dscapture-launcher.cia"):
        if not os.path.isfile(os.path.join(ROOT, p)):
            print("FAIL missing build artifact %s (run without --no-build)" % p)
            return 1
    os.makedirs(a.out, exist_ok=True)
    rev = git_rev()
    stage_dir = os.path.join(a.out, "sdpackage-" + rev)
    zip_path = os.path.join(a.out, "3ds-capture-sd-%s.zip" % rev)
    placed = stage(stage_dir)
    make_zip(stage_dir, zip_path)
    verifier = os.path.join(ROOT, "tools", "verify_package2.py")
    ok = True
    for target in (stage_dir, zip_path):
        r = subprocess.run([sys.executable, verifier, target], capture_output=True, text=True)
        last = (r.stdout.strip().splitlines() or ["(no output)"])[-1]
        print("verify_package2 %s: %s" % (os.path.basename(target), last))
        if r.returncode != 0:
            ok = False
            print(r.stdout)
    print("files placed: %d" % len(placed))
    print("zip:    %s" % zip_path)
    print("size:   %d bytes" % os.path.getsize(zip_path))
    print("sha1:   %s" % digest(zip_path, "sha1"))
    print("sha256: %s" % digest(zip_path, "sha256"))
    print("RESULT %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
