# LANE 14 — WITNESS CAPTURE TAB

The CAPTURE tab is built and integrated into The Witness
(`~/workspace/the-witness/`, app v4.0 → **v4.1**). It is the PC
viewer for the WCF2 picture stream (DESIGN Phase 3): console
screens as JPEG over TCP 39733, inside the existing app, as a
sixth tab (LIVE, SESSIONS, BUILDS, **CAPTURE**, SETTINGS, HELP).

## The JPEG spike — measured first, then built around the number

Tk cannot decode JPEG and the app is stdlib-only, so
`app/wcapture.py` carries a pure-Python baseline JPEG decoder
written for this lane (Huffman entropy decode, separable IDCT
with the multiply-accumulate in `sum(map(mul, …))`, DC-only
block shortcut, nearest-neighbour chroma upsampling).

Measured on this dev VM against the encoder-hosttest lane's
real 400×240 frames (the task brief's `results/frames` path is
actually `results/*.jpg` in that lane), median of 5 runs:

| Frame | Format | Decode time | Decode ceiling |
|---|---|---|---|
| spike-q70.jpg (flat test card) | 400×240, q70, 4:2:0 | **149 ms** (137–173) | ~6.7 fps |
| photo-q70.jpg (photo content) | 400×240, q70, 4:2:0 | **393 ms** (352–427) | ~2.5 fps |
| photo-q70-444.jpg | 400×240, q70, 4:4:4 | ~620–780 ms | ~1.5 fps |

Correctness vs Pillow/libjpeg on the same files: photo-q70
MAE 0.54, max abs error 14; fixture quadrants within ±3. The
one visible deviation is the flat test card's hard chroma
edges (max error ~111 at the edge pixels) — that is the
nearest-neighbour chroma upsampling; smooth content is
unaffected. Not hidden, just priced in.

**What that buys, honestly:** a working tab at a **~2–3 fps
display rate for real game content** (up to ~6 fps on flat
content), against a stream that may run at 30 fps. The
architecture makes the number cost display rate only:

- the socket thread never decodes — it frames, CRC-checks and
  drops each frame into a one-deep-per-screen slot;
- a decode worker thread takes a frame only when free
  (drop-if-busy): a stale undecoded frame is replaced by the
  newest and counted (`display_dropped`, shown on the tab);
- events reach the UI through a bounded queue (8), newest
  frame per screen wins again at the `_poll` drain.

The picture is always recent; it is never every frame, and
the tab says how many were skipped.

## What was built

- **`app/wcapture.py`** (new, headless, no tkinter): WCF2
  StreamParser (buffered, splits on header_len + payload_len
  only — partial reads are the normal case), PROTOCOL §2.6
  validation in order (CRC failure = drop one frame and
  continue; header failure = DesyncError → close + rediscover,
  never a byte-scan resync; a WCF1 magic is named as a legacy
  console), per-screen wrapping counter-gap drop counting
  (gap > 2³¹ = reset, not an avalanche), STREAM_END handling,
  one auto-reconnect through last-known then stop (§6.4.5),
  the §5.2 ladder table + quality→rung display mapping, the
  JPEG decoder above, and `build_packet` (the selftest's
  fixture generator; its output matches PROTOCOL §2.8's
  worked example byte-for-byte, asserted in the suite).
- **`app/wdiscovery.py`** (new): the discovery-viewer lane's
  `discovery.py` vendored in — last-known → unicast UDP-probe
  sweep → TCP-connect sweep → manual passthrough. No
  broadcast anywhere. wcapture drives it with persistence
  OFF: the last-known IP is only emitted (`cap_persist`) after
  the first CRC-valid frame, and the UI then saves it into
  the `capture_last_ip` setting (§6.4.4's anti-poisoning rule).
- **Settings**: `capture_last_ip` (text), `capture_port`
  (int, 39733), `capture_screen` (choice both/top/bottom) —
  in BOTH `DEFAULTS` and `SETTING_INFO`, so they appear on
  the Settings tab for free and survive `save()`.
- **UI (`wui.py`)**: `WitnessApp._build_capture_tab()` called
  from `_build()` after BUILDS; state banner in wtheme state
  words/glyphs, Find-my-console (Accent), Disconnect, typed-IP
  entry + connect, both screens at native size in Card frames,
  stats line (received / dropped / corrupt / display-shed /
  KB/s) and the ladder line. `_poll()` drains capture events
  and repaints only on change (`_cap_cache`). Capture core is
  started/stopped with the app. Shortcuts extended
  `range(5)` → `range(6)`; 5 new `capture_*` tooltips; a
  CAPTURE section in `whelp.HELP_SECTIONS`; `APP_VERSION`
  4.0 → 4.1; CHANGELOG + app README updated.
- **No viewer→console control path exists in WCF2**
  (PROTOCOL §1.3: the data channel is strictly one-way), so
  per the brief's fallback the controls are connect /
  discover / manual-IP + rung display. Noted here and in the
  module docstring, the Help text, and the tab itself.

## Selftests

Part 10 added to `wselftest.py` (24 checks): JPEG fixture
decode → dimensions + quadrant pixels; garbage → JpegError
only; PPM route; byte-at-a-time framing of a 3-packet stream;
PROTOCOL §2.8 worked example; counter gaps (0,1,4 → 2
dropped); corrupt-CRC stream survival; bad magic and
over-ceiling `payload_len` → DesyncError; WCF1 naming; ladder
ordering + rung mapping; discovery against a local TCP
fixture (remembered-IP hit without a sweep, nothing-listening
→ None in deadline, dead address → plain manual-entry state,
malformed manual address → ValueError, manual passthrough
floor); a full socket end-to-end run (connect → 2 frames →
decode event → persist event only after CRC-valid frame);
capture settings round-trip + per-key fallback + real
settings.json byte-identical. All fixtures are generated
in-test (an embedded 265-byte libjpeg fixture; WCF2 packets
from `wcapture.build_packet`).

- Before: **SELFTEST PASS (145/145)**
- After: **SELFTEST PASS (169/169)** — Part 9's two
  hard-coded counts (15 settings keys, Ctrl+1…5 mirror) were
  updated to the new truth (18 keys, Ctrl+1…6).
- `polish-checks/smoke_ui.py`: tab list updated to include
  CAPTURE (and the HELP index 4 → 5); **SMOKE PASS** under
  Xvfb — tabs `['LIVE', 'SESSIONS', 'BUILDS', 'CAPTURE',
  'SETTINGS', 'HELP']`, every tab selects and paints,
  settings form now 17 controls.
- `shot_ui.py` for tab index 3 in dark + light: both render;
  the dark shot was eyeballed — banner, controls, both screen
  cards and the ladder line all paint in the app's tokens.

## Honest limits

- **Display rate ~2–3 fps** on photo-like content with the
  pure-Python decoder (measured above). This is a viewer for
  checking what the console is showing, not a smooth video
  feed. A faster route would break stdlib-only (ctypes to a
  system libjpeg is the obvious candidate — deliberately not
  taken: it is platform-dependent and outside the app's
  install story).
- Chroma upsampling is nearest-neighbour: hard chroma edges
  fringe versus a fancy upsampler (max ~111 on one test-card
  edge pixel; smooth content MAE < 1 vs libjpeg).
- Decoder scope: baseline DCT, 8-bit, restart markers
  supported; progressive / arithmetic-coded JPEG raise
  JpegError and are counted as decode failures. WCF2 pins
  baseline 4:2:0, so a conforming stream never needs more.
- The vendored discovery module's `PROTOCOL_VERSION`
  constant is the lane's original 1 and it does not gate
  probe answers on the version byte (PROTOCOL pins 2). The
  gate that matters — trust/persist only after a valid WCF2
  frame stream — lives in wcapture; the divergence is noted
  in `wdiscovery.py`'s docstring.
- Discovery timing differs slightly from PROTOCOL §6.4's
  exact probe cadence (the vendored module uses threaded
  0.5 s-timeout passes with 5 s deadlines instead of 64/s
  pacing): the stack order, fallbacks and manual floor are
  as specified; the cadence is the lane module's, kept
  verbatim rather than rewritten.
- No hardware run yet (RECON checklist step 20): no console
  sysmodule exists to stream to the tab. The Azahar/hardware
  verdict is still owed when the console side lands.
- `wcapture` runs two daemon threads (manager + decode
  worker) where wcore runs one; the decode worker is the
  drop-if-busy shed point and is documented as such.

## Files touched

- New: `the-witness/app/wcapture.py`,
  `the-witness/app/wdiscovery.py`
- Edited: `the-witness/app/wui.py`, `wsettings.py`,
  `wtooltip.py`, `whelp.py`, `wselftest.py`,
  `the-witness/app/README.md`, `the-witness/CHANGELOG.md`,
  `the-witness/polish-checks/smoke_ui.py`
- This summary: `3ds-capture/lanes/witness-capture-tab/TAB.md`
- Not touched: DESIGN.md, tools/, spike trees, other lanes,
  the UDP log path (wcore/wsessions/LIVE tabs).
