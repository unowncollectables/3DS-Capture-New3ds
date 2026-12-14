#!/usr/bin/env pythonw
"""THE WITNESS -- windowed launcher (no console window).

This is the file the Desktop / Start Menu shortcuts point at.
Windows runs .pyw files with pythonw.exe, which has no console:
the app just opens as a window, like a real program.

pythonw also means sys.stdout / sys.stderr may be None -- any
stray print would raise, and an unhandled exception would vanish
without a trace. So both are routed to witness-app.log beside
this file first: if the app ever dies, the log says why.

The plain `python witness.py` path still works for development
(and is the only way to run --selftest, which needs a console).
"""

import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP_DIR)

if sys.stdout is None or sys.stderr is None:
    try:
        _log = open(os.path.join(APP_DIR, "witness-app.log"),
                    "a", buffering=1)
        if sys.stdout is None:
            sys.stdout = _log
        if sys.stderr is None:
            sys.stderr = _log
    except OSError:
        pass

import witness  # noqa: E402

if __name__ == "__main__":
    witness.main()
