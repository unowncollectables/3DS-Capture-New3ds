# THE WITNESS -- the app

## New: the 3DS CAPTURE screen (v4.1)

The Witness now has a **3DS CAPTURE** tab (fourth tab, Ctrl+4): your
New 3DS's top and bottom screens, live, inside The Witness -- no
separate viewer to run.

- **Connect:** start the capture module on the 3DS, then click
  **Find my 3DS** (it tries the last console that worked, then sweeps
  your Wi-Fi). Or type the address the 3DS launcher shows and click
  **Connect**. The address is remembered after the first real picture.
- **Live view + status:** both screens at native size (2x when the window
  is big enough, or pick 1x / 2x), a coloured state banner in the
  Witness style, and a status line: fps per screen, kbps, dropped /
  corrupt frames, quality rung, decoder.
- **Buttons:** Screenshot (PNG of each screen), Record (one .avi per
  screen, start/stop), Stop / Disconnect, Open recordings folder, and
  **Load capture.log...** which reads the module's log from the SD card
  and explains it in plain English (it runs the repo's
  `tools/parse_capture_log.py`).
- **OBS:** the "Share with OBS" tick serves the pictures on this PC only
  (http://127.0.0.1:8090/obs/top and /obs/bottom).
- **Never freezes:** pictures arrive and decode on background threads
  (`wcapture.CaptureCore`); recordings are written by their own thread;
  the log is parsed on a worker thread. The window only paints the newest
  frame.

Screenshots and recordings go to a `3ds-capture` folder inside the
Witness captures folder (Settings > Captures folder).

**Install on Windows with no command line:** unzip / clone the repo, then
double-click `witness\INSTALL-CAPTURE.bat` once. It makes the Python
environment (needs Python 3.12+ from python.org), installs Pillow and puts a
**Witness (3DS Capture)** shortcut on the Desktop. From then on, double-click
that. Step-by-step: `../docs/WINDOWS-QUICKSTART.md`.

How it is put together (for developers):

| File | What |
|---|---|
| `wcapturetab.py` | the screen: `CaptureController` (no Tk; receiver, stats, screenshot, record, OBS, log reader) + `CaptureTab` (the Tk view) |
| `wcapture.py`, `wdiscovery.py`, `wsession.py`, `wfastdecode.py` | the WCF2 receiver, decoder and discovery (see `CAPTURE-MODULES.md`) |
| `../spike2-full/viewer_extras.py` | AVI recorder + OBS feed, reused |
| `../tools/parse_capture_log.py` | capture.log reader, reused |
| `wselftest_capture.py` | headless selftest for the screen (drives the console simulator) |
| `../tools/witness_capture_ui_smoke.py` | real-window smoke test (needs a display / xvfb) |

Test it: `python witness.py --selftest` (headless; runs the screen against
`tools/console_simulator2.py`) or `make test` from the repo root.

Not yet proven on real hardware: nothing here has talked to an actual 3DS.

---
**Run it:** unzip anywhere → double-click `INSTALL.bat` once (or right-click `install-shortcut.ps1` → "Run with PowerShell") → double-click the **The Witness** shortcut on your Desktop or Start Menu, forever after. It opens as a window — no console, no terminal left hanging.

Leave it running before you launch a game on the console: every
port's test build streams its witness log to it live over Wi-Fi
(UDP 39731), and the record of a hang is already here the moment
it happens. The Witness is infrastructure, not an event: it
starts listening on its own, can start minimized, and sits in
the system tray on Windows with its icon carrying the state
colour (green / red / grey) — a glance at the taskbar is a
status check. Where there's no tray, the window icon itself
carries the colour.

**What's new in v4 (the polish release):** a SETTINGS tab with
every setting in one place, each explained in one plain sentence
(connection, alerts and sound with a cue-volume choice, theme —
dark or a new warm light — text size, an automatic Ghost Packet
when a session ends, and a reset-to-defaults button); a HELP tab
that explains the state words, the packets and the shortcuts in
plain English; tooltips on the controls that matter (hover and
they explain themselves); state banners that carry a shape as
well as a colour and a word (● WORKING, ▲ LOADING, ◆ WITNESS
STALE, ■ CRASHED, ○ DISCONNECTED), so colour is never the only
signal; a "Waiting for your 3DS…" first-run panel instead of a
blank window; friendly error dialogs instead of anything
technical (details fold away, ready to send to Ghost); and a
robustness pass underneath (bounded queues and caches, a
lock-guarded receiver). Your settings, captures and verdicts
from v3 carry over untouched. Full list: `../CHANGELOG.md`.

What it shows you:

- **LIVE** — one tab per console. The state word is the product:
  green WORKING (progress counters moving; a long load is
  WORKING too, because the load counters climb), red CRASHED
  only when packets keep coming but every engine counter has
  frozen (it names the waypoint it froze on), grey DISCONNECTED
  once the stream stops, with a "last seen" note. Builds with
  the W31LIVE heartbeat (Sam B33+) add two quieter reads, both
  fed by the sampler's stamp-free view of the engine: steel-blue
  LOADING (the stamps are dark but a load bracket is open or the
  load counters are climbing — the detail line carries the
  load's own description and progress; a sub-state of WORKING
  that never alerts) and amber WITNESS STALE (the heartbeat's
  raw counters are moving where the stamps are blind, so the
  banner blames the witness, not the game: "I can't see the
  engine"). CRASHED then means both views agree nothing moved.
  Under it: the
  session clock and time-in-state, the current phase in plain
  words, and the stream health (datagrams/sec, % lost, and a
  good/rough/bad read — so a bad night can be blamed on the
  Wi-Fi or the game, correctly). A crash fires the alert:
  window flash, bell, and the sound cues (a falling two-tone
  for crashed, a low blip for disconnected, a soft tick when
  it recovers — mutable in the header).
- **What's happening** — the plain-English layer, right under
  the detail line on every live tab: ONE live sentence ("Playing
  Hatshepsut — about 20 fps, running fine"; "Loading level 2 —
  brushes, 78%, running very slow (one item took 51 s)";
  "Frozen — the engine stopped answering") plus a short event
  feed beneath it in the same words — loads starting and
  finishing with their durations, bad draws caught with a
  running count, queue censuses, memory warnings, stalls — each
  stamped with the session time. It translates the stream as it
  arrives (Sam's load stages, draw catches, census and watchdog
  lines; JK's model dumps, PACK16 and texture failures; Jak's
  DGO link receipts, state errors and the (play) return), and
  lines it doesn't know stay out — the raw feed is one
  checkbutton away (Feed), and the panel has its own
  "What's happening" toggle beside it.
- **Your verdict, at the source** — Works / Locked up / Crashed
  buttons plus a note line, right on the live tab and in the
  library. Verdicts are stored beside the captures and ride
  into every summary, digest and packet.
- **Screenshots** — received frames appear in the tab, are
  saved as PNGs, and line up in a filmstrip. The frame on
  screen when a crash hits is PINNED (red border): it is never
  overwritten, by anything. Click any frame to save a copy.
- **Live view** (builds that carry the v3 video sender; Sam
  next, per the rollout) — the per-tag **Stills / Live / Off**
  toggle asks the console for a 5 fps live view of the top
  screen: tile-delta frames that degrade under loss instead of
  dying whole (a partial frame is labelled PARTIAL and repairs
  itself a frame later). **● Record** writes every displayed
  frame into the session's frames folder; reopen the session
  and **Watch recording** replays the run's pictures at the
  cadence they arrived — the moment a bug happened, on the PC,
  no phone camera required. Recordings ride the Ghost Packet
  like every other frame. Design + the console-side budget:
  `../LIVE-VIEW-DESIGN.md`.
- **The digest** — when a session ends, a `*-digest.txt` is
  written beside its capture on its own: plain summary up top,
  then the evidence index (every park episode with wall-clock
  and session time, the frozen waypoint, packet loss incl. the
  worst minute, the phase timeline, and the transition-ring
  excerpt around each crash). Dwell episodes the W31LIVE
  heartbeat explains are filed as load time, not stalls: the
  digest and the summary carry a "Time loading" figure and a
  LOADING section, and a load-only session files CLEAN. The
  Digest button shows it any time, live or from the library.
- **The Ghost Packet** — one click, one zip:
  `ghostpacket-<GAME>-<BUILD>-<date>.zip` with the capture, the
  digest, the summary, your verdict and the session's frames.
  That zip is the whole evidence bundle — drop it in chat.
- **SESSIONS** — every capture in the folder, indexed (a
  corrupt index repairs itself; it's quarantined and rebuilt,
  never trusted). Browse, search by metadata, or search the
  capture TEXT itself ("Search lines" — waypoint names, banner
  words) and jump from a hit to its session. Reopen any session
  on a scrubbable dwell timeline with its park episodes, gaps
  and ring lines.
- **BUILDS** — the programme's testing memory: per game, per
  build, every run with its outcome, duration and your verdict.
  Select two runs and Compare: their dwell timelines overlay,
  parks marked, with the one-line answer to "did it park at
  the same place?"
- **SETTINGS** — every setting in one place, each with a
  one-line plain description: the listening port and captures
  folder, beep / flash / sound cues and their volume, the raw
  feed and What's-happening toggles, the theme (dark / light)
  and text size (Normal / Large / Largest), an automatic Ghost
  Packet when a session ends, tray and start-minimized — plus
  a Reset to defaults button. Anything that only applies on
  Stop-and-Start or the next start says so in its description.
- **HELP** — the whole app explained in plain English: what
  the state words mean and what to do about each, Ghost
  Packets, verdicts, screenshots and live view, the library,
  keyboard shortcuts (F5 refreshes, Ctrl+F jumps to search,
  Ctrl+1…5 switch tabs, Esc closes pop-ups), and what to check
  if a console doesn't show up.

Quiet guards: a header warning appears if the captures disk
gets low (under 250 MB free; louder under 50), before a capture
can fail mid-run.

Notes:

- Captures land beside the app (`witness-<GAME>-<BUILD>-<time>.log`,
  frames under `frames/`, digests beside the captures) unless
  you point the captures folder elsewhere in the window.
- No network setup, ever: while listening, the app broadcasts
  a tiny "the witness is here" beacon every couple of seconds,
  and witness builds adopt its source address as their
  unicast target automatically (frame traffic waits for that
  adoption — broadcast bursts are what killed the early
  screenshots; see `../FRAME-DIAGNOSIS.md`). A `witness.cfg`
  override exists for exotic networks and is never required.
- Moving this folder breaks the shortcuts (they point into
  it) — just re-run the installer from the new spot.
- Development: `python witness.py` runs the same app with a
  console; `python witness.py --selftest` checks it headless
  (145 checks: core, state model, W31LIVE heartbeat states,
  library incl. load-episode reclassification and the
  terminal-park rule, verdicts, digest, ghost packet, frames,
  health, search, history, index repair, malformed packets,
  tray icons, v3 live view — tile-delta assembly, ACK base
  sync, discovery beacon, run recorder — the plain-English
  layer, incl. a full replay of Sam B45's session against its
  acceptance beats, and the v4 surfaces: settings round-trip
  and validation, theme contrast, tooltip and help content,
  sound-cue volume shapes, and the robustness caps).
  `witness.pyw` is the windowed launcher the shortcuts use;
  `mklogo.py` regenerates `logo.png` / `witness.ico`.
- The wire protocol lives at
  `~/workspace/programme-support/witness-protocol.md`.
