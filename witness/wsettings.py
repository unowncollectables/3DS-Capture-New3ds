"""THE WITNESS -- persistent settings.

settings.json lives in the app folder (beside witness.py), never in
the process working directory. The captures folder defaults to the
app folder for the same reason v1's receiver was fixed: a program
launched from a shortcut must not scatter its evidence into
whatever directory Windows happened to start it in (Nate's captures
once landed in System32).

This module is also the Settings page's data layer: SETTING_INFO
describes every key in plain words (what it is, what kind of value
it takes, which section of the page it belongs in, and whether a
change needs a restart to bite), so the page can be built from the
schema instead of hard-coding a second copy of it that would drift.

load() is deliberately forgiving, because settings.json is a file
Nate (or an older build) may have edited, truncated or half-written:
a missing or corrupt file yields the factory defaults, unknown
stored keys are ignored, and -- new with the extended schema -- a
stored value of the wrong SHAPE falls back to that one key's
default instead of poisoning the app. One bad value must never
take the good ones (or the whole app) down with it: a port stored
as text, a switch stored as a word, or a choice the current build
does not offer are all replaced per-key, and everything else loads
exactly as stored. That tolerance is also what makes old files
safe: a settings.json written by any earlier build (only the
original ten keys) loads with its custom values kept and every
newer key at its default.
"""

import json
import os

APP_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_PATH = os.path.join(APP_DIR, "settings.json")

DEFAULTS = {
    "port": 39731,
    "bind": "",
    "outdir": APP_DIR,      # captures folder; default: the app folder
    "beep_on_park": True,
    "flash_on_park": True,
    "sound_cues": True,     # wsound cues on crash/disconnect/recovery
    "sound_volume": "medium",   # how strong the wsound cues feel
                                # (wsound approximates loudness with
                                # cue shape -- winsound has no
                                # volume control; see wsound.py)
    "geometry": "",         # last window size/position ("1080x720+40+40")
    "tray_icon": True,      # system-tray presence on Windows (wtray);
                            # off-Windows the window icon carries state
    "start_minimized": False,   # open iconic: infrastructure, not
                                # an event (the tray/taskbar icon
                                # still shows the state colour)
    "show_feed": True,      # live feed pane visible (calm-UI toggle)
    "show_plain": True,     # "What's happening" plain-language pane
                            # visible (calm-UI toggle). This key was
                            # read/written by wui long before it was
                            # declared here, so save() silently
                            # dropped it and the toggle never
                            # survived a restart -- declaring it is
                            # the fix, not a new feature.
    "theme": "dark",        # window colour scheme
    "text_size": "normal",  # reading size for the app's text
    "packet_autosave": False,   # save a Ghost Packet on its own
                                # whenever a session ends, instead
                                # of only when Nate asks for one
    # -- the 3DS CAPTURE screen (wcapturetab) --------------------
    "capture_last_ip": "",      # last console that really streamed
                                # (saved only after a valid frame)
    "capture_port": 39733,      # the console's TCP picture port
    "capture_autoconnect": False,   # look for the console as soon
                                    # as The Witness opens
    "capture_filter": "Clean",
    "capture_size": "auto",     # picture size on the screen
    "capture_obs": False,       # also serve the pictures to OBS on
                                # this PC (127.0.0.1 only)
}

# Plain-words description of every key, for the Settings page.
# "restart_note" is None when a change applies straight away; when
# it is a string it says, honestly, what has to happen before the
# change bites -- a setting that silently does nothing until a
# restart is a setting that looks broken.
SETTING_INFO = {
    "port": {
        "label": "Listening port",
        "description": "The network port The Witness listens on for your console's updates.",
        "kind": "int",
        "choices": None,
        "section": "Connection",
        "restart_note": "Applies the next time listening restarts — press Stop, then Start.",
    },
    "bind": {
        "label": "Network address to listen on",
        "description": "Which network address on this PC The Witness listens on — leave it blank unless you know you need a specific one.",
        "kind": "text",
        "choices": None,
        "section": "Connection",
        "restart_note": "Needs The Witness to be closed and reopened to take effect.",
    },
    "outdir": {
        "label": "Captures folder",
        "description": "The folder where recordings, screenshots and packets are saved.",
        "kind": "path",
        "choices": None,
        "section": "Connection",
        "restart_note": None,
    },
    "beep_on_park": {
        "label": "Beep when the game parks",
        "description": "Play the original bell sound when the game stops moving and looks parked.",
        "kind": "bool",
        "choices": None,
        "section": "Alerts and sound",
        "restart_note": None,
    },
    "flash_on_park": {
        "label": "Flash when the game parks",
        "description": "Flash the window when the game stops moving and looks parked, so you notice even with the sound off.",
        "kind": "bool",
        "choices": None,
        "section": "Alerts and sound",
        "restart_note": None,
    },
    "sound_cues": {
        "label": "Sound cues",
        "description": "Play short sounds when the game crashes, disconnects or starts moving again.",
        "kind": "bool",
        "choices": None,
        "section": "Alerts and sound",
        "restart_note": None,
    },
    "sound_volume": {
        "label": "Sound cue volume",
        "description": "How noticeable the crash, disconnect and recovery sounds are.",
        "kind": "choice",
        "choices": ["low", "medium", "high"],
        "section": "Alerts and sound",
        "restart_note": None,
    },
    "show_plain": {
        "label": "What's happening panel",
        "description": "Show the plain-language panel that explains what The Witness is seeing.",
        "kind": "bool",
        "choices": None,
        "section": "Reading and display",
        "restart_note": None,
    },
    "show_feed": {
        "label": "Live feed panel",
        "description": "Show the live feed of raw updates arriving from the console.",
        "kind": "bool",
        "choices": None,
        "section": "Reading and display",
        "restart_note": None,
    },
    "theme": {
        "label": "Colour theme",
        "description": "Whether the window uses dark colours or light colours.",
        "kind": "choice",
        "choices": ["dark", "light"],
        "section": "Reading and display",
        "restart_note": "Takes effect next time The Witness starts.",
    },
    "text_size": {
        "label": "Text size",
        "description": "How big the text in The Witness is, if you want it easier to read.",
        "kind": "choice",
        "choices": ["normal", "large", "largest"],
        "section": "Reading and display",
        "restart_note": "Takes effect next time The Witness starts.",
    },
    "packet_autosave": {
        "label": "Save a packet when a session ends",
        "description": "Automatically save a Ghost Packet when a session ends, so the evidence is kept even if you forget.",
        "kind": "bool",
        "choices": None,
        "section": "Captures",
        "restart_note": None,
    },
    "geometry": {
        "label": "Window size and position",
        "description": "The window's last size and place on screen, remembered automatically when The Witness closes.",
        "kind": "text",
        "choices": None,
        "section": "Startup and window",
        "restart_note": "Remembered automatically — it applies next time The Witness opens.",
    },
    "tray_icon": {
        "label": "System tray icon",
        "description": "Show The Witness in the system tray by the clock, coloured to match what the game is doing.",
        "kind": "bool",
        "choices": None,
        "section": "Startup and window",
        "restart_note": "Takes effect next time The Witness starts.",
    },
    "start_minimized": {
        "label": "Start minimised",
        "description": "Open The Witness minimised, so it runs quietly in the background from the start.",
        "kind": "bool",
        "choices": None,
        "section": "Startup and window",
        "restart_note": "Takes effect next time The Witness starts.",
    },
    "capture_last_ip": {
        "label": "Last 3DS address",
        "description": "The address of the last 3DS that really streamed pictures. The 3DS Capture screen tries it first. Filled in for you; clear it to forget it.",
        "kind": "text",
        "choices": None,
        "section": "3DS Capture",
        "restart_note": None,
    },
    "capture_port": {
        "label": "3DS picture port",
        "description": "The network port the 3DS capture module sends pictures on. Leave it at 39733 unless you changed it on the 3DS.",
        "kind": "int",
        "choices": None,
        "section": "3DS Capture",
        "restart_note": "Takes effect next time The Witness starts.",
    },
    "capture_autoconnect": {
        "label": "Look for the 3DS when Witness opens",
        "description": "Start searching for your 3DS the moment The Witness opens, so the 3DS Capture screen connects by itself.",
        "kind": "bool",
        "choices": None,
        "section": "3DS Capture",
        "restart_note": "Takes effect next time The Witness starts.",
    },
    "capture_filter": {
        "label": "3DS preview filter",
        "description": "Clean reduces compression noise. Smooth blends pixels. Pixel keeps hard edges. Applies to the preview and pop-outs only.",
        "kind": "choice",
        "choices": ["Clean", "Smooth", "Pixel"],
        "section": "3DS Capture",
        "restart_note": None,
    },
    "capture_size": {
        "label": "3DS picture size",
        "description": "Auto fits both screens to the window. Choose 1x or 2x to limit enlargement. Double-click a screen to open a separate viewer.",
        "kind": "choice",
        "choices": ["auto", "1x", "2x"],
        "section": "3DS Capture",
        "restart_note": None,
    },
    "capture_obs": {
        "label": "Share the pictures with OBS",
        "description": "Also serve the 3DS pictures on this PC only (http://127.0.0.1:8090) so OBS can show them as a Browser Source.",
        "kind": "bool",
        "choices": None,
        "section": "3DS Capture",
        "restart_note": "Takes effect next time The Witness starts.",
    },
}


def _is_valid(key, value):
    """True when `value` is a shape `key` can actually use.

    Driven by SETTING_INFO so the page and the loader can never
    disagree about what a key accepts. Note the bool trap: in
    Python True is an int (isinstance(True, int) is True), so the
    port check must refuse bools explicitly or a stored `true`
    would pass as port 1.
    """
    kind = SETTING_INFO[key]["kind"]
    if kind == "bool":
        return isinstance(value, bool)
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        if key in ("port", "capture_port"):
            return 1 <= value <= 65535
        return True
    if kind == "choice":
        return value in SETTING_INFO[key]["choices"]
    # "text" and "path" are both plain strings; anything else
    # (a number, a list, null) cannot be shown or used as one.
    return isinstance(value, str)


def _clean(settings):
    """A full settings dict with every value validated: any key
    missing or holding an unusable value gets its factory default,
    so callers never have to defend themselves against the file."""
    out = {}
    for key, default in DEFAULTS.items():
        value = settings.get(key, default) if isinstance(
            settings, dict) else default
        out[key] = value if _is_valid(key, value) else default
    return out


def load():
    settings = dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as fh:
            stored = json.load(fh)
        if isinstance(stored, dict):
            for key in DEFAULTS:
                if key in stored:
                    settings[key] = stored[key]
    except (OSError, ValueError):
        pass
    return _clean(settings)


def save(settings):
    out = _clean(settings)
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1, sort_keys=True)
    except OSError:
        pass
    return out


def reset_defaults():
    """Write the factory defaults (every key, geometry back to "")
    and return them -- the Settings page's "start over" button, so
    a tangled settings.json is one click from a known-good state."""
    return save(dict(DEFAULTS))
