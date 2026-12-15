# 3DS Capture — New 3DS

**Our own system-level screen streaming for the New Nintendo 3DS.** Both
screens, the HOME menu, and every title — streamed over Wi-Fi to a PC
viewer, capture-card style, without a capture card.

This is original homebrew, written for this project. NTR CFW and HzMod
were studied as design input only; no code or binaries from either ship
here. The aim is to beat them on the axes that matter: both screens at
once, a module that stays out of the game's way under hard CPU/memory
budgets, discovery that actually finds the console, and setup that is
one tap — not a per-boot ritual of launching injectors and typing IP
addresses.

## Download and set up

Get both ZIPs from the [v0.1.0 Preview release](https://github.com/unowncollectables/3DS-Capture-New3ds/releases/tag/v0.1.0).

| Download | Where it goes |
|---|---|
| **3DS-Capture-SD.zip** | Extract to the root of your **New 3DS / New 2DS** SD card. |
| **Witness-Windows.zip** | Extract to a normal folder on your Windows PC. Requires Python 3.12 or newer from python.org. |

1. On the handheld, enable Luma3DS's **Enable loading external FIRMs and modules** setting. Back up any existing capture config before copying the SD ZIP. Open **3dscapture-launcher** in the Homebrew Launcher and start capture. The included launcher CIA is an optional alternate shortcut; the Homebrew Launcher does not need it.
2. On the PC, double-click **witness → INSTALL-CAPTURE.bat** once. Open **Witness (3DS Capture)**, choose **3DS Capture**, then connect. Keep the PC and handheld on the same trusted Wi-Fi network. If auto-discovery does not find the console, enter its LAN IP. Do not forward capture ports to the internet.
3. The included default streams a test pattern. After it connects, stop capture and back up `3ds-capture/config.txt`. For real screenshots and gameplay, copy `config-examples/46-fb-bit31-native-20.txt` over `config.txt` and restart capture. Its 20 FPS cap and 5 FPS bottom-screen floor are settings, not guarantees. Keep the default module for this profile.
4. In Witness Game Mode, **F6** is raw video, **F7** enhances actual incoming frames without interpolation, **I** toggles Motion 60, and **R** starts or stops MP4 recording.

The release includes [checksums](https://github.com/unowncollectables/3DS-Capture-New3ds/releases/download/v0.1.0/SHA256SUMS.txt). The separate **Compact Preview SD ZIP** is for experimenting with reduced-resolution Motion mode (profile 45); use one SD bundle at a time. Start with the standard download.

## Architecture (Option B)

- A tiny capture program with **its own title identity**
  (`00040130000caa02`), stored as a single file on the SD card and
  served by Luma's loader from `/luma/sysmodules/`.
- A small Homebrew-Launcher **launcher**: one tap per boot starts the
  capture program; from that tap it stays resident for the whole
  session — HOME menu, every game, game switches — until you stop it
  or reboot.
- Frames are JPEG-encoded on the console in 32-line slices (no
  full-frame encode buffer) and streamed in the **WCF2** protocol
  (see `docs/PROTOCOL.md`) to a PC viewer; the Witness app's Capture
  tab is the viewer (`witness/` is the Witness app, now in this repo; the
  3DS CAPTURE tab is `witness/wcapturetab.py`). Windows: double-click
  `witness\INSTALL-CAPTURE.bat` once, then the **Witness (3DS Capture)** icon.
- An adaptive quality ladder sheds frame rate and quality under
  pressure rather than ever spending more than its budget
  (≤1.5 MB of buffers, ≤25% of one core averaged over a second).
- Discovery does not rely on broadcast: last-known address first,
  then a unicast probe sweep, then manual entry.

## Safety — the rule this project is built on (§0)

**SD-card only. Zero NAND writes. Nothing stock is replaced, patched,
or shadowed — ever.**

The complete set of files this project places on a console is listed in
`DESIGN.md` §0.4/§11.4. Delete those files (or boot without the SD
card) and the console is completely stock, with no trace. An earlier
design that would have shadowed the stock NFC/amiibo module's identity
for autostart was **rejected by the owner**; "starts by itself at
power-on" is permanently off the promise list. Every console-side
build is audited against this rule from the built binary itself
(`docs/AUDIT-*.md`): file-system access is Direct-SDMC only.

## Preview status

The project owner has streamed real screens from a physical New 3DS and tried the Witness picture modes. This is an experimental release, not a guarantee of native FPS, low overhead, or compatibility in every title. Capture may fall back to the test pattern if it cannot read a framebuffer. Occasional tearing is still under investigation. F7 displays real frames; Motion 60 interpolates on the PC and does not increase the handheld's actual capture rate.

The release build runs the PC capture tests and checks the module IDs, service permissions, and SD package layout. See [the capture details](docs/CAPTURE.md), [the Windows quick start](docs/WINDOWS-QUICKSTART.md), and [the test plan](session-plan/SESSION-CARD.md) for troubleshooting. If you report a problem, include the profile, what was on each screen, and a redacted capture log. Do not post private recordings or network addresses.

## Quick start (PC side, no console needed)

```
make test                                           # every PC-side self-test in one go (Linux/macOS)
python tools/run_all_selftests.py                   # same thing, any OS
python -m venv .venv && .venv\Scripts\activate     # Windows (use source .venv/bin/activate on Linux/macOS)
pip install -r requirements.txt
python spike2-full/pc_viewer.py --selftest          # protocol + decoder self-test
python tools/console_simulator2.py                  # fake console on 127.0.0.1:39733 (separate terminal)
python spike2-full/pc_viewer.py 127.0.0.1           # live viewer against the simulator
python spike2-full/pc_viewer.py --probe 192.168.x.y # discovery probe against a real console
python tools/verify_package.py --selftest           # package safety verifier self-test
python tools/verify_package2.py --selftest          # hardened verifier (v2) self-test
python tools/parse_capture_log.py --selftest        # capture-log parser self-test
python tools/session_triage.py --help               # one-session triage (needs the two above)
```

The viewer needs Pillow and Tk (Tk ships with the python.org installer;
on Debian/Ubuntu: `sudo apt install python3-tk`). `--help` lists
`--port`, `--scale` and `--no-probe`. Lint with `pip install -r
requirements-dev.txt && ruff check .`.

The console side builds with devkitPro (devkitARM, libctru, the
`3ds-libjpeg-turbo` portlib) plus `makerom` from Project_CTR, built
from source: `BUILDING.md` section 1.0 has the exact commands. Then
`make console` builds the module, both probes and the launcher, and
`make test-all` runs everything including the console builds and the
CXI program-ID gate.

Installing on a console: only via the test packages and the session
card (`session-plan/SESSION-CARD.md`, `BUILDING.md` section 9), which
place exactly the listed SD files and verify them first with
`tools/verify_package2.py`. Nothing is ever installed to NAND.
Opt-in toggles in `sdmc:/3ds-capture/config.txt` (all off by default;
with none of them set the module behaves exactly as before):

| Key | What it does | Needs |
|---|---|---|
| `capture_source=fb` | stream the real screens instead of the test pattern; any frame that can't be read falls back to the pattern | Luma (bit31), or the -ext CXI |
| `fb_method=auto\|bit31\|vram\|gsp` | how fb finds/reads the framebuffers (`docs/CAPTURE.md` §1) | vram/gsp: -ext CXI |
| `capture_eye=right` | top screen streams the 3D right eye (when 3D is on) | -- |
| `fb_select=bottom` | pick the live buffer the way Rosalina does | -- |
| `fb_snapshot=on` | read each half-res frame in one burst before encoding (less tearing; +72,000 B heap) | -- |
| `fb_cache=flush` | flush our cached view of the frame before reading (stale/ghost frames via the VRAM window) | -ext CXI |
| `sleep_pause=on` | pause encoding while the lid is shut | -ext CXI |
| `encode_core=1` / `2` | run the encoder on core 1 (or New 3DS core 2); falls back if refused | -ext CXI |
| `encoder_reuse=on`, `tcp_sndbuf_kb=N` | performance A/B toggles | -- |

`module-stream/build.sh` builds `3dscapture.cxi` (default exheader) and
`3dscapture-ext.cxi` (+gsp::Gpu, +ptm:u, read-only VRAM mapping, cores
0-1 + core-2 flag); both are program ID `00040130000caa02`, copy one.
Details and the capture research: `docs/CAPTURE.md`.

The viewer shows a status line (fps, kbit/s, drops, resolution, idle
warning). Keys: `h` help, `s` PNG screenshots, `r` record to MJPEG
`.avi` (one per screen), `l` stacked/side-by-side, `o` clean mode,
`q` quit. It remembers the last console IP, layout and window position.
For OBS: `--http` serves `http://127.0.0.1:8090/obs/top` (Browser
Source) and `/top.mjpg`; `--obs [--borderless]` gives a fixed,
chrome-free window for Window Capture; `--no-window` runs headless.
**Windows, start to finish: `docs/WINDOWS-QUICKSTART.md`.**
**Ready-to-test SD card zip: `make sdpackage`** (both CXIs, launcher,
configs, `3ds-capture/TESTING.txt`; built and checked with
verify_package2 into `../3ds-capture-out/`).

## Layout

- `module-stream/` — the streaming capture module (capture behind an
  interface; synthetic source until the probe verdict lands)
- `module-probe/`, `module-probe2/` — Phase 1 probe modules: the
  capture-path battery and its logging
- `launcher/` — the one-tap Homebrew-Launcher launcher
- `spike/`, `spike2-*/` — the staged proof apps (grab → transport →
  viewer)
- `witness/` — The Witness app (log receiver + the 3DS CAPTURE screen) and its capture modules
- `tools/` — console simulators (+ reference parser), package safety
  verifiers, capture-log parser, session triage, encoder calibration,
  test fixtures, `run_all_selftests.py`
- `docs/` — protocol, mechanism proof, safety audits, decision
  records, branch follow-ups
- `test-package-*/` — test cards and package records (payloads are
  built, not stored here)
- `DESIGN.md` — the governing design, including §0 safety and the
  §11 Option B decision · `BUILDING.md` — how to rebuild everything,
  including third-party tool provenance · `SHIFT-REPORT.md`,
  `BACKLOG.md` — the working record

## Third-party tools

Builds use devkitPro (devkitARM, libctru, portlibs libjpeg-turbo) and
Project_CTR's `makerom`/`ctrtool` (built from their open-source tree).
None of their binaries are vendored in this repository; versions,
hashes, and sources are recorded in `BUILDING.md` §1.

## License

MIT — see `LICENSE`. (Owner's choice at first publication; the
third-party tools above keep their own licenses and are not covered
by this one.)
