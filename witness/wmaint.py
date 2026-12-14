"""THE WITNESS -- maintenance: index self-repair + disk guard.

Two quiet failure modes, handled before they can bite:

  * witness-index.json is a parse cache. If it is corrupt (a
    killed write, a disk hiccup), the library must rebuild it
    from the captures -- never fail, never trust it. The session
    scanner already re-parses every capture and rewrites the
    cache, so repair is: validate the JSON, and if it's bad,
    quarantine it (renamed, not deleted -- evidence discipline
    applies to our own files too) and let the next scan rebuild.
  * Captures are evidence. If the disk fills mid-run, the record
    of the crash is the thing that gets truncated. The guard
    reports free space so the UI can warn Nate BEFORE a session
    starts, in plain words, while there's still time to act.

No Tkinter; the selftest drives all of it against temp folders.
"""

import json
import os
import shutil

import wsessions

WARN_FREE_MB = 250        # under this: warn
CRITICAL_FREE_MB = 50     # under this: the next capture may fail


def index_status(folder):
    """'ok' (valid JSON object, or no index yet), or 'corrupt'."""
    path = os.path.join(folder, wsessions.INDEX_NAME)
    if not os.path.exists(path):
        return "ok"
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return "corrupt"
    return "ok" if isinstance(data, dict) else "corrupt"


def repair_index(folder):
    """Quarantine a corrupt index and rebuild it by scanning.
    Returns (repaired: bool, sessions_found: int). A healthy
    index is left exactly as it was."""
    if index_status(folder) != "corrupt":
        lib = wsessions.SessionLibrary(folder)
        return False, len(lib.scan())
    path = os.path.join(folder, wsessions.INDEX_NAME)
    quarantine = path + ".corrupt"
    n = 2
    while os.path.exists(quarantine):
        quarantine = "%s.corrupt-%d" % (path, n)
        n += 1
    try:
        os.rename(path, quarantine)
    except OSError:
        try:
            os.remove(path)
        except OSError:
            pass
    lib = wsessions.SessionLibrary(folder)
    sessions = lib.scan()          # re-parses + rewrites the cache
    return True, len(sessions)


def free_space_mb(folder):
    """Free megabytes on the volume holding `folder`, or None if
    it can't be determined (never guess)."""
    try:
        usage = shutil.disk_usage(folder)
    except OSError:
        return None
    return usage.free / (1024.0 * 1024.0)


def disk_guard(folder):
    """(level, message): level is 'ok' / 'warn' / 'critical'.
    The message is plain words for the header -- empty when ok."""
    free = free_space_mb(folder)
    if free is None:
        return "ok", ""
    if free < CRITICAL_FREE_MB:
        return "critical", (
            "DISK ALMOST FULL -- %.0f MB free. The next capture "
            "could fail mid-run. Free space now." % free)
    if free < WARN_FREE_MB:
        return "warn", (
            "Disk getting full -- %.0f MB free in the captures "
            "folder." % free)
    return "ok", ""
