"""THE WITNESS -- sound cues.

Nate tests standing at the console, PC across the room: an audible
cue reaches him in a way a banner never will. Three cues, kept
short and gentle (this is the beep-boop he likes, with a job):

  crashed()       two-tone blip, falling -- the engine froze
  disconnected()  one lower blip -- the stream went away
  recovered()     one soft, very short tick -- it's moving again

winsound is stdlib on Windows, which is where Nate runs this.
Everywhere else the cues are silent no-ops (the module must import
and run headless for the selftest). Beeps run on a daemon thread:
winsound.Beep blocks, and the UI must never wait on a sound.

The `enabled` flag is the persisted mute setting (wsettings
"sound_cues", default on); the UI sets it at startup and whenever
the toggle changes. The legacy park bell in wui predates this
module and is untouched.

The `volume` setting (wsettings "sound_volume": "low" / "medium" /
"high", default "medium") is an APPROXIMATION, honestly labelled:
winsound.Beep takes a frequency and a duration and has no volume
or amplitude control at all, so nothing here can make the speaker
genuinely quieter or louder. What it can change is how NOTICEABLE
a cue feels: "low" plays a single, shorter version of each cue,
"medium" is exactly the cues this module has always played, and
"high" repeats each cue with a stronger second element so it
carries across the room. The UI sets `volume` at startup and
whenever the setting changes, the same way it sets `enabled`.
"""

import threading

try:
    import winsound
except ImportError:             # not Windows: cues are no-ops
    winsound = None

enabled = True
volume = "medium"

# Cue shapes per volume level: [(frequency Hz, duration ms), ...].
# "medium" is the original cue set, unchanged -- anyone who never
# touches the setting hears exactly what they have always heard.
_CUES = {
    "low": {
        # single and short: present, but easy to miss on purpose
        "crashed": [(659, 60)],
        "disconnected": [(440, 80)],
        "recovered": [(1046, 30)],
    },
    "medium": {
        "crashed": [(880, 90), (659, 140)],
        "disconnected": [(440, 160)],
        "recovered": [(1046, 45)],
    },
    "high": {
        # the medium cue, then a repeat with a longer second
        # element: the same voice, saying it twice so it lands
        "crashed": [(880, 90), (659, 140), (880, 90), (659, 200)],
        "disconnected": [(440, 160), (440, 200)],
        "recovered": [(1046, 45), (1046, 80)],
    },
}


def _beep(freq_ms):
    """Play [(freq, ms), ...] on a daemon thread; never blocks."""
    if not enabled or winsound is None:
        return

    def _play():
        try:
            for freq, ms in freq_ms:
                winsound.Beep(freq, ms)
        except Exception:
            pass

    threading.Thread(target=_play, daemon=True).start()


def _cue(name):
    # An unrecognised volume value (a hand-edited setting, a newer
    # build's word) falls back to "medium" rather than going
    # silent: a cue at the wrong strength beats no cue at all.
    shapes = _CUES.get(volume, _CUES["medium"])
    _beep(shapes[name])


def cue_crashed():
    _cue("crashed")


def cue_disconnected():
    _cue("disconnected")


def cue_recovered():
    _cue("recovered")
