#!/usr/bin/env python3
"""THE WITNESS -- live log receiver for the New 3DS ports (app v4).

One program on Nate's PC serves every port's test builds: consoles
stream their witness log live over Wi-Fi (UDP 39731), and the
record of a hang or crash is already here the moment it happens.

Normal launch is the "The Witness" shortcut (see README.md in
this folder): it runs witness.pyw under pythonw.exe -- a window,
no console. The console entry below still works for development:

    python witness.py              # the window (live + sessions)
    python witness.py --selftest   # headless check, no window

The window has a LIVE view (per-tag status wall, feed, screenshots,
park alert) and a SESSIONS library (every capture in the captures
folder, indexed -- browse, search, and reopen one on a timeline
with its park episodes and transition-ring lines).

Captures keep the standing per-tag filename pattern
(witness-<GAME>-<BUILD>-<timestamp>.log) and land in the captures
folder -- settings.json beside this file; default is this folder,
never the process working directory.

Protocol: programme-support/witness-protocol.md. Rollout:
../ADOPTION.md. Stdlib only; Tkinter ships with Python on Windows.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser(
        description="THE WITNESS -- live-log receiver (v4)")
    ap.add_argument("--port", type=int, default=None,
                    help="UDP port (default: settings, else 39731)")
    ap.add_argument("--bind", default=None,
                    help="address to bind (default: all interfaces)")
    ap.add_argument("--outdir", default=None,
                    help="captures folder (default: settings, else "
                         "the folder this program lives in)")
    ap.add_argument("--selftest", action="store_true",
                    help="headless check of the core + session "
                         "library, then exit")
    args = ap.parse_args()

    if args.selftest:
        import wselftest
        return wselftest.run_selftest()

    import wui
    return wui.run(port=args.port, bind=args.bind, outdir=args.outdir)


if __name__ == "__main__":
    sys.exit(main())
