"""wfastdecode -- fast JPEG decode path for The Witness Capture tab.

S2 Lane A2 implementation of Lane A1's spec (DECODE-RECON.md SS4).

WHAT THIS IS: a drop-in replacement for wcapture.decode_jpeg as the
decode entry point used by the Capture tab's decode worker. It tries
Pillow first (measured by A1 at ~1 ms per 400x240 q70 frame, vs
hundreds of ms for the built-in decoder) and falls back to
wcapture's existing pure-Python decoder -- byte-for-byte untouched --
whenever Pillow is absent OR Pillow fails on a frame. The fallback
is automatic and total: on a machine with no Pillow installed this
module behaves exactly like today's app, just slower, and says so
in plain English (see decoder_notice()) instead of crashing.

CONTRACT (identical to wcapture.decode_jpeg):
    decode_jpeg_fast(data) -> (width, height, rgb_bytes)
    rgb_bytes is width*height*3, row-major, top row first, R,G,B
    order. Raises wcapture.JpegError -- and only JpegError -- on
    anything undecodable, so the decode worker's existing
    decode_failed counting keeps working unchanged.

PER-FRAME PATH REPORTING: every successful decode records which
path served it. Read it via last_decode_path() (the path of the
most recent frame), PATH_COUNTS (running totals per path), or use
decode_with_path(data), which returns (w, h, rgb, path). The tab's
status line shows DECODER_NAME; the selftest uses the per-frame
reporting to prove the fast path is really the one serving frames.

INTEGRATION: A3 either copies this file into the app folder beside
wcapture.py (it imports decode_jpeg/JpegError from wcapture), or
pastes the marked block into wcapture.py itself per A1 SS4. See
IMPL.md in this lane for the exact steps. No settings key: decoder
choice is automatic only (A1 SS4.7).
"""

import io as _io
import threading as _threading

from wcapture import JpegError, decode_jpeg

# ---------------------------------------------------------------------
# Fast-path probe -- once, at import (A1 SS4.1). Any failure at all
# (no Pillow, broken Pillow, partial install) means "absent": the
# app must run on the fallback, never crash at startup.
# ---------------------------------------------------------------------
try:
    from PIL import Image as _PILImage
    _HAVE_PIL = True
except Exception:
    _PILImage = None
    _HAVE_PIL = False

#: Which decoder is live on this machine: "pillow" or "pure-python".
DECODER_NAME = "pillow" if _HAVE_PIL else "pure-python"

#: Pillow version string when importable, else None (diagnostics).
try:
    import PIL as _PIL_pkg
    PILLOW_VERSION = getattr(_PIL_pkg, "__version__", "unknown")
except Exception:
    PILLOW_VERSION = None

# ---------------------------------------------------------------------
# Per-frame path reporting.
# ---------------------------------------------------------------------
_lock = _threading.Lock()
_last_path = None

#: Running totals: how many frames each path has served, plus how
#: many times Pillow was tried, failed, and the fallback rescued
#: the frame (pillow_errors). A rising pillow_errors with a healthy
#: stream means Pillow is present but unhappy -- visible, not silent.
PATH_COUNTS = {"pillow": 0, "pure-python": 0, "pillow_errors": 0}


def _record(path, pillow_error=False):
    global _last_path
    with _lock:
        PATH_COUNTS[path] += 1
        if pillow_error:
            PATH_COUNTS["pillow_errors"] += 1
        _last_path = path


def last_decode_path():
    """Path that served the most recent frame: "pillow",
    "pure-python", or None if nothing has been decoded yet."""
    with _lock:
        return _last_path


def decoder_notice():
    """Plain-English status sentence for the tab / startup log.

    Empty string when the fast path is live. When it is not, one
    calm sentence: what is missing, what it costs, that everything
    still works. Never an error, never a traceback."""
    if _HAVE_PIL:
        return ""
    return ("The fast picture decoder (Pillow) is not installed, so "
            "capture pictures will update slowly using the built-in "
            "decoder. Everything else works as normal.")


# ---------------------------------------------------------------------
# The decode entry point.
# ---------------------------------------------------------------------
def _decode_with_pillow(data):
    """Decode via Pillow. Returns (w, h, rgb_bytes) in the app
    contract: convert("RGB") guarantees R,G,B byte order (the
    BGR trap A1 recorded for PyTurboJPEG does not exist here) and
    exactly w*h*3 bytes for any input size -- 400x240 top screen,
    320x240 bottom screen, 4:2:0 or 4:4:4, greyscale or colour.
    Raises JpegError on anything Pillow cannot decode; Pillow's
    own exceptions never escape."""
    try:
        with _PILImage.open(_io.BytesIO(data)) as im:
            rgb = im.convert("RGB")
            w, h = rgb.size
            raw = rgb.tobytes()
    except JpegError:
        raise
    except Exception as exc:
        raise JpegError("Pillow: %s" % (exc,)) from exc
    if len(raw) != w * h * 3:
        raise JpegError("Pillow: short pixel buffer (%d bytes for "
                        "%dx%d)" % (len(raw), w, h))
    return w, h, raw


def decode_with_path(data):
    """decode_jpeg_fast plus the serving path:
    returns (width, height, rgb_bytes, path) where path is
    "pillow" or "pure-python". Raises JpegError if neither path
    can decode the data."""
    if _HAVE_PIL:
        try:
            w, h, rgb = _decode_with_pillow(data)
            _record("pillow")
            return w, h, rgb, "pillow"
        except JpegError:
            # Pillow present but refused this frame: give the
            # built-in decoder its chance before declaring the
            # frame bad. (On genuinely corrupt data the fallback
            # raises JpegError too, and that is what propagates.)
            w, h, rgb = decode_jpeg(data)
            _record("pure-python", pillow_error=True)
            return w, h, rgb, "pure-python"
    w, h, rgb = decode_jpeg(data)
    _record("pure-python")
    return w, h, rgb, "pure-python"


def decode_jpeg_fast(data):
    """Drop-in replacement for wcapture.decode_jpeg: identical
    signature, identical contract, JpegError-only failures.
    Pillow first when available; the untouched pure-Python
    decoder otherwise, or if Pillow errors on the frame."""
    w, h, rgb, _path = decode_with_path(data)
    return w, h, rgb
