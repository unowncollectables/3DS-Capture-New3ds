"""THE WITNESS -- Windows system-tray presence (stdlib only).

Design
------
The tray icon is a second, ambient copy of the live-state signal the
main window already shows: a small eye/disc glyph recoloured per
state -- WORKING green, WARN amber (degraded / stalling), CRASHED
red, DISCONNECTED grey (IDLE shares the grey). Double-clicking (or
single-clicking) the tray icon asks the app to restore its window
via ``TrayIcon.restore_requested``, a threading.Event the UI polls;
this module never touches Tkinter itself.

Two halves, deliberately unequal in ambition:

* Icon art is pure byte-writing and platform-independent. The glyph
  is rasterised from plain distance maths (state-coloured ring,
  ink-white sclera, dark pupil -- the mklogo eye reduced to what
  survives at 16 px), then encoded by hand: .ico files in the
  classic BMP form (BITMAPINFOHEADER + BGRA XOR bitmap + AND mask,
  struct-packed) because LoadImageW has loaded that form forever,
  and PNGs as zlib filter-0 RGB scanlines for Tk's iconphoto.

* The tray itself is raw ctypes against shell32/user32 -- a
  message-only window, a WNDPROC, Shell_NotifyIconW, and a
  GetMessageW loop on a daemon thread. It only ever runs on
  Windows; every entry point is wrapped so a failure just leaves
  ``available`` False and never propagates into the app.

Fallback (documented, lives in wui, not here): if the tray is
unavailable -- non-Windows, or any Win32 call failed -- the app
instead colours its own window / taskbar icon with the state icon
(``state_png_bytes`` via Tk iconphoto). Nothing in the app depends
on the tray existing.
"""

import ctypes
import os
import struct
import tempfile
import threading
import zlib

# State colours -- the same hexes wui paints its banners with.
STATE_COLORS = {
    "WORKING": (0x2E, 0x8B, 0x57),       # #2e8b57
    "WARN": (0xE8, 0xA3, 0x3D),          # #e8a33d
    "CRASHED": (0xD4, 0x2B, 0x2B),       # #d42b2b
    "DISCONNECTED": (0x66, 0x66, 0x66),  # #666666
    "IDLE": (0x66, 0x66, 0x66),          # pre-stream: same grey
}
STATES = ("WORKING", "CRASHED", "DISCONNECTED", "WARN")

_BG = (0x10, 0x0F, 0x12)        # #100F12 -- app background / pupil
_INK = (245, 238, 228)          # #F5EEE4 -- sclera, as mklogo's INK

_ICON_SIZES = (32, 16)          # what the tray actually asks for
_SS = 4                         # supersample per axis for AA


def _state_rgb(state):
    return STATE_COLORS.get(str(state).upper(), STATE_COLORS["DISCONNECTED"])


def _render_rgba(state, size):
    """Rasterise the glyph to `size` x `size` rows of (r, g, b, a).

    One classification per subpixel (ring / sclera / pupil /
    outside), averaged over an _SS x _SS grid -- deterministic,
    no floating state, and at <= 48 px trivially cheap.
    """
    color = _state_rgb(state)
    c = size / 2.0
    r_out = size * 0.47
    r_ring = size * 0.30         # ring's inner edge; inside is sclera
    r_pupil = size * 0.155
    rows = []
    for py in range(size):
        row = []
        for px in range(size):
            acc = [0.0, 0.0, 0.0, 0.0]
            for sy in range(_SS):
                dy = py + (sy + 0.5) / _SS - c
                for sx in range(_SS):
                    dx = px + (sx + 0.5) / _SS - c
                    d = (dx * dx + dy * dy) ** 0.5
                    if d <= r_pupil:
                        rgb, a = _BG, 255.0
                    elif d <= r_ring:
                        rgb, a = _INK, 255.0
                    elif d <= r_out:
                        rgb, a = color, 255.0
                    else:
                        continue
                    acc[0] += rgb[0] * a
                    acc[1] += rgb[1] * a
                    acc[2] += rgb[2] * a
                    acc[3] += a
            n = float(_SS * _SS)
            if acc[3] <= 0.0:
                row.append((0, 0, 0, 0))
            else:
                # un-premultiply: colour averaged over covered
                # subpixels only, alpha carries the coverage
                row.append((int(round(acc[0] / acc[3])),
                            int(round(acc[1] / acc[3])),
                            int(round(acc[2] / acc[3])),
                            int(round(acc[3] / n))))
        rows.append(row)
    return rows


# ------------------------------------------------------------------
# ICO (BMP payload) + PNG writers -- platform-independent.
# ------------------------------------------------------------------

def _bmp_payload(state, size):
    """One ICO image payload: BITMAPINFOHEADER + bottom-up BGRA
    XOR bitmap + AND mask (bit set = transparent)."""
    rows = _render_rgba(state, size)
    xor = bytearray()
    and_row = ((size + 31) // 32) * 4   # AND rows pad to 32 bits
    mask = bytearray()
    for row in reversed(rows):          # BMP scanlines are bottom-up
        mrow = bytearray(and_row)
        for x, (r, g, b, a) in enumerate(row):
            xor += bytes((b, g, r, a))
            if a == 0:
                mrow[x // 8] |= 0x80 >> (x % 8)
        mask += mrow
    head = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0,
                       len(xor) + len(mask), 0, 0, 0, 0)
    return head + bytes(xor) + bytes(mask)


def _ico_bytes(state):
    head = struct.pack("<HHH", 0, 1, len(_ICON_SIZES))
    offset = 6 + 16 * len(_ICON_SIZES)
    entries = b""
    payloads = []
    for size in _ICON_SIZES:
        data = _bmp_payload(state, size)
        entries += struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32,
                               len(data), offset)
        offset += len(data)
        payloads.append(data)
    return head + entries + b"".join(payloads)


def state_icon_paths(directory):
    """{state: .ico path} for the four tray states, generating any
    missing file into `directory` (created if needed). Existing
    files are left alone -- generation is deterministic, so a
    rewrite would produce identical bytes anyway."""
    os.makedirs(directory, exist_ok=True)
    paths = {}
    for state in STATES:
        path = os.path.join(directory, "witness-%s.ico" % state.lower())
        if not os.path.exists(path):
            with open(path, "wb") as fh:
                fh.write(_ico_bytes(state))
        paths[state] = path
    return paths


def state_png_bytes(state, size=48):
    """PNG bytes of the glyph on the app's dark background (#100F12),
    RGB, filter-0 scanlines -- for Tk iconphoto fallback use."""
    rows = _render_rgba(state, size)
    raw = bytearray()
    for row in rows:
        raw.append(0)
        for r, g, b, a in row:
            if a == 255:
                raw += bytes((r, g, b))
            elif a == 0:
                raw += bytes(_BG)
            else:                       # composite over the bg
                t = a / 255.0
                raw += bytes((int(round(r * t + _BG[0] * (1 - t))),
                              int(round(g * t + _BG[1] * (1 - t))),
                              int(round(b * t + _BG[2] * (1 - t)))))

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


# ------------------------------------------------------------------
# Win32 tray. All ctypes.windll access is lazy (inside methods,
# after the os.name check); the structs below are plain ctypes and
# import safely anywhere. Handles are all c_void_p -- one width,
# pointer-correct on Win32/Win64, far fewer declarations to get
# wrong than a full wintypes mirror.
# ------------------------------------------------------------------

class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", ctypes.c_uint),
                ("lpfnWndProc", ctypes.c_void_p),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", ctypes.c_void_p),
                ("hIcon", ctypes.c_void_p),
                ("hCursor", ctypes.c_void_p),
                ("hbrBackground", ctypes.c_void_p),
                ("lpszMenuName", ctypes.c_wchar_p),
                ("lpszClassName", ctypes.c_wchar_p)]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("hWnd", ctypes.c_void_p),
                ("uID", ctypes.c_uint), ("uFlags", ctypes.c_ulong),
                ("uCallbackMessage", ctypes.c_uint),
                ("hIcon", ctypes.c_void_p),
                ("szTip", ctypes.c_wchar * 128),
                ("dwState", ctypes.c_ulong),
                ("dwStateMask", ctypes.c_ulong),
                ("szInfo", ctypes.c_wchar * 256),
                ("uTimeoutOrVersion", ctypes.c_uint),
                ("szInfoTitle", ctypes.c_wchar * 64),
                ("dwInfoFlags", ctypes.c_ulong),
                ("guidItem", _GUID), ("hBalloonIcon", ctypes.c_void_p)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _MSG(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p), ("message", ctypes.c_uint),
                ("wParam", ctypes.c_size_t),
                ("lParam", ctypes.c_ssize_t),
                ("time", ctypes.c_ulong), ("pt", _POINT)]


_NIM_ADD, _NIM_MODIFY, _NIM_DELETE = 0x0, 0x1, 0x2
_NIF_MESSAGE, _NIF_ICON, _NIF_TIP = 0x1, 0x2, 0x4
_WM_DESTROY, _WM_QUIT = 0x0002, 0x0012
_WM_LBUTTONUP, _WM_LBUTTONDBLCLK = 0x0202, 0x0203
_WM_TRAY = 0x0400 + 1                    # WM_USER + 1
_IMAGE_ICON = 1
_LR_LOADFROMFILE, _LR_DEFAULTSIZE = 0x0010, 0x0040
_HWND_MESSAGE = -3
_CLASS_NAME = "TheWitnessTrayWindow"


def _win32():
    """Bind the user32/shell32 functions we use, with signatures.
    Windows-only: callers check os.name first."""
    user32 = ctypes.windll.user32
    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32
    vp, uint = ctypes.c_void_p, ctypes.c_uint
    user32.CreateWindowExW.argtypes = [ctypes.c_ulong, ctypes.c_wchar_p,
        ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, vp, vp, vp, vp]
    user32.CreateWindowExW.restype = vp
    user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
    user32.RegisterClassW.restype = ctypes.c_ushort
    user32.DefWindowProcW.argtypes = [vp, uint, ctypes.c_size_t,
                                      ctypes.c_ssize_t]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.LoadImageW.argtypes = [vp, ctypes.c_wchar_p, uint,
                                  ctypes.c_int, ctypes.c_int, uint]
    user32.LoadImageW.restype = vp
    user32.PostMessageW.argtypes = [vp, uint, ctypes.c_size_t,
                                    ctypes.c_ssize_t]
    user32.PostMessageW.restype = ctypes.c_int
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostQuitMessage.restype = None
    user32.GetMessageW.argtypes = [ctypes.POINTER(_MSG), vp, uint, uint]
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [ctypes.POINTER(_MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(_MSG)]
    user32.DispatchMessageW.restype = ctypes.c_ssize_t
    kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    kernel32.GetModuleHandleW.restype = vp
    shell32.Shell_NotifyIconW.argtypes = [ctypes.c_ulong,
                                          ctypes.POINTER(_NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = ctypes.c_int
    return user32, shell32, kernel32


def _load_icon(user32, path):
    return user32.LoadImageW(None, path, _IMAGE_ICON, 0, 0,
                             _LR_LOADFROMFILE | _LR_DEFAULTSIZE)


class TrayIcon(object):
    """System-tray presence. Every method is safe to call on any
    platform and after any failure: worst case, nothing happens
    and ``available`` stays False."""

    def __init__(self):
        self.restore_requested = threading.Event()
        self.available = False
        self._thread = None
        self._hwnd = None
        self._nid = None
        self._icon_paths = {}
        self._wndproc = None       # kept alive: ctypes callback
        self._user32 = None
        self._shell32 = None

    def start(self, icon_dir=None):
        """Bring the tray icon up (DISCONNECTED at first). Returns
        True only once the icon is actually registered; False on
        non-Windows or any failure."""
        if os.name != "nt":
            return False
        if self._thread is not None and self._thread.is_alive():
            return self.available
        try:
            if icon_dir is None:
                icon_dir = os.path.join(tempfile.gettempdir(),
                                        "the-witness-icons")
            self._icon_paths = state_icon_paths(icon_dir)
            self._user32, self._shell32, _ = _win32()
        except Exception:
            self.available = False
            return False
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="witness-tray")
        self._thread.start()
        return True

    def _run(self):
        """Tray thread: message-only window + NIM_ADD + pump."""
        try:
            user32, shell32, kernel32 = _win32()
            self._user32, self._shell32 = user32, shell32
            wndproc_type = ctypes.WINFUNCTYPE(
                ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint,
                ctypes.c_size_t, ctypes.c_ssize_t)

            def wndproc(hwnd, msg, wparam, lparam):
                if msg == _WM_TRAY:
                    if lparam in (_WM_LBUTTONUP, _WM_LBUTTONDBLCLK):
                        self.restore_requested.set()
                    return 0
                if msg == _WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            self._wndproc = wndproc_type(wndproc)
            wc = _WNDCLASSW()
            wc.lpfnWndProc = ctypes.cast(self._wndproc,
                                         ctypes.c_void_p).value
            wc.hInstance = kernel32.GetModuleHandleW(None)
            wc.lpszClassName = _CLASS_NAME
            # 0 just means "class already registered" on a restart
            # inside one process; CreateWindowExW is the real test.
            user32.RegisterClassW(ctypes.byref(wc))
            hwnd = user32.CreateWindowExW(
                0, _CLASS_NAME, "THE WITNESS", 0, 0, 0, 0, 0,
                ctypes.c_void_p(_HWND_MESSAGE), None, wc.hInstance, None)
            if not hwnd:
                return
            self._hwnd = hwnd
            nid = _NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
            nid.hWnd = hwnd
            nid.uID = 1
            nid.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP
            nid.uCallbackMessage = _WM_TRAY
            nid.hIcon = _load_icon(user32,
                                   self._icon_paths["DISCONNECTED"])
            nid.szTip = "THE WITNESS"
            if not shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(nid)):
                return
            self._nid = nid
            self.available = True
            msg = _MSG()
            while True:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:       # WM_QUIT (0) or error (-1)
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            pass
        finally:
            self.available = False

    def set_state(self, state):
        """Swap the tray icon + tooltip to `state`. No-op unless
        the tray is live."""
        if not self.available or self._nid is None:
            return
        try:
            key = str(state).upper()
            if key == "IDLE":
                key = "DISCONNECTED"
            path = self._icon_paths.get(key)
            if path is None:
                return
            hicon = _load_icon(self._user32, path)
            if not hicon:
                return
            self._nid.hIcon = hicon
            self._nid.uFlags = _NIF_ICON | _NIF_TIP
            self._nid.szTip = "THE WITNESS -- %s" % str(state).upper()
            self._shell32.Shell_NotifyIconW(_NIM_MODIFY,
                                            ctypes.byref(self._nid))
        except Exception:
            pass

    def stop(self):
        """Remove the tray icon and end the message loop."""
        try:
            if self._nid is not None and self._shell32 is not None:
                self._shell32.Shell_NotifyIconW(
                    _NIM_DELETE, ctypes.byref(self._nid))
        except Exception:
            pass
        self._nid = None
        self.available = False
        try:
            if self._hwnd is not None and self._user32 is not None:
                # WM_QUIT addressed to the window still lands on
                # this thread's queue and ends GetMessageW.
                self._user32.PostMessageW(self._hwnd, _WM_QUIT, 0, 0)
        except Exception:
            pass
        self._hwnd = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
