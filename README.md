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
  tab is the endgame viewer (`witness/` holds its capture modules).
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

## Honest status

**Nothing in this repository has run on a console yet.**

Proven, PC-side and independently verified: the WCF2 protocol, the PC
viewer and discovery (against a simulator emitting byte-identical
frames through the same encoder), the Luma module build chain, the
probe and streaming modules' structure and exheaders, the package
safety verifier, and ~260k fuzz cases plus multi-hour soaks of the
streaming chain.

Awaiting hardware: whether a standalone module can read the
framebuffers (the gating question), real ARM11 encode cost, and
discovery on a real LAN. The next step is one session on a development
console — see `session-plan/SESSION-CARD.md`, which runs the staged
test packages in order. Test packages themselves (SD payloads) are
deliberately **not** in this tree; they are assembled per
`BUILDING.md` and verified with `tools/verify_package.py`.

## Quick start (PC side, no console needed)

```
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

The console-side C code builds with devkitPro (needs `make`); see
`BUILDING.md`. `makerom` (Project_CTR) is needed for the `.cxi` step
only — the ELF and `.3dsx` targets build without it.

## Layout

- `module-stream/` — the streaming capture module (capture behind an
  interface; synthetic source until the probe verdict lands)
- `module-probe/`, `module-probe2/` — Phase 1 probe modules: the
  capture-path battery and its logging
- `launcher/` — the one-tap Homebrew-Launcher launcher
- `spike/`, `spike2-*/` — the staged proof apps (grab → transport →
  viewer)
- `witness/` — the Witness app's capture modules (viewer side)
- `tools/` — console simulator, package safety verifier, session
  triage, encoder calibration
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
Project_CTR's `makerom`/`ctrtool`. None of their binaries are vendored
in this repository; versions, hashes, and official download sources
are recorded in `BUILDING.md` §1.

## License

MIT — see `LICENSE`. (Owner's choice at first publication; the
third-party tools above keep their own licenses and are not covered
by this one.)
