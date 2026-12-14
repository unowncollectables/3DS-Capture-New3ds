# 3DS Capture — Design for Our Own System-Level Screen-Streaming Module

**Status:** Design + implementation in progress. As of the 2026-12-11 long
shift (section 9): the stream protocol (WCF2) is pinned, the sysmodule
build chain works, a Phase 1 probe module and a streaming module
(capture stubbed) are built and structurally verified, the §0 code audit
is signed clean for every tree, and Test Packages #2 and #3 are staged
and verifier-gated. Nothing has run on hardware yet — the dev-unit runs
in section 9.5 are the next step.
**Date:** 2026-12-11 (updated same day, long shift — see section 9)
**Owner:** Nate
**Working name:** 3DS Capture (final name TBD)

This is a design for Nate's **own** system-level 3DS screen-streaming module — a
"capture card" for the whole console, not tied to any game, plugin, or title.

NTR CFW and HzMod are **design input only**. Neither is the deliverable, and
neither will be shipped, repackaged, or depended on. They are studied here
because they prove what works, what does not, and where the traps are.

Language in this document is deliberately plain. Where a mechanism detail
comes from general 3DS scene knowledge rather than the verified research
summarised in sections 1 and 2, it is phrased as such and treated as an
assumption to be confirmed, not a fact to build on blind.

---

## 0. Safety — the hard constraint that overrides everything else

Nate, 2026-12-11, verbatim:

> "i do not want to put anything on these consoles that may brick it so you watch your shit with that"

This is not a preference. It is a binding design requirement on **every
phase** of this project, including every future feature. Any feature that
would require violating it is out of scope by definition, no matter how
useful it would be.

### 0.1 SD-card only

- The streamer is a Luma-loaded module living **entirely as files on the
  SD card**, in the `/luma/sysmodules/*.cxi` model described in section 3.
- **Zero NAND writes.**
- **Zero FIRM changes.**
- **Zero system-title installs or modifications.**
- **Zero ctrnand / B9S-level anything.**
- The module makes no persistent change to the console itself. At runtime it
  lives in RAM only, loaded from the SD card at boot by the already-installed
  Luma3DS setup. When the console powers off, nothing of it remains on the
  console.

### 0.2 Rejected by name — on safety grounds

The following approaches are **rejected in this design by name**. They are
not fallbacks, not later options, and not to be re-proposed without Nate
explicitly reopening this section:

1. **Installing custom or modified system titles to NAND.**
   Rejected: it writes to the one place a mistake can brick the console, and
   removal/recovery is no longer a file delete.
2. **Patched or custom FIRM.**
   Rejected: FIRM is the boot chain. Touching it converts a bad module into a
   potentially unbootable console.
3. **Replacing or patching stock sysmodules in place.**
   Rejected: this is HzMod's replace-the-OS-piece shape (see section 2). It
   is rejected here on safety grounds **in addition to** HzMod's performance
   and maintenance problems. Our module must be additive-only: a new file
   alongside the stock system, never a modification of a stock component.
4. **Any ctrnand-resident fork of Luma.**
   Rejected: moving the loader itself into ctrnand puts our code's footprint
   inside NAND. The loader stays exactly where Nate's existing, working
   Luma3DS setup already has it; we add one removable SD-card file to a
   folder Luma already scans.
5. **Anything at the B9S level.**
   Rejected: out of scope entirely. This project does not touch the boot
   chain at any layer.

If a technical problem appears to "need" one of the above, the correct
outcome is to stop, redesign within the SD-card-only constraint, or declare
that part impossible under the constraint — not to escalate into NAND.

### 0.3 The failure-mode property, and how the design proves it

**Claim to prove:** if the module misbehaves — crashes, hangs, corrupts its
own state, or is simply unwanted — deleting its files from the SD card, or
booting without the SD card inserted, returns a **completely stock boot with
no trace of it**.

**Why the design gives that property:**

- The module is loaded from the SD card at boot. It is never copied to NAND,
  never registered in a NAND-resident database by this package, and never
  installs a title.
- The module writes nothing to NAND at runtime. Its config is read from the
  SD card; its log (if enabled) is written to the SD card. No settings are
  stored anywhere else.
- Luma3DS loading a `.cxi` from `/luma/sysmodules/` is, per general scene
  knowledge, a scan-and-load of files present in that folder: a file that is
  not there is not loaded. There is no leftover hook installed elsewhere for
  it to depend on, because this design installs no hook anywhere else.
- Booting without the SD card removes the file from the boot entirely. There
  is nothing on the console for the boot to find.

**Residual honesty:** this proof rests on the module itself behaving as
specified — i.e. that the shipped code in fact performs zero NAND writes.
That is a code-audit and testing obligation in every phase (section 6), not
something the file layout alone can guarantee. The Phase 1 gate therefore
includes an explicit check: review the module's service/file access and
confirm there is no NAND write path, before any hardware package is made.

### 0.4 Every file the package places on the SD card

This is the complete list. If a future build needs a file not on this list,
the list is updated in this document **first**, with Nate's knowledge, before
that build ships.

| # | Path on SD card | What it is / what it does |
|---|---|---|
| 1 | `/luma/sysmodules/3dscapture.cxi` | The module itself. The only executable file in the package. Loaded by Luma3DS at boot because it sits in the folder Luma scans for custom sysmodules. **Name and identity fixed by the 2026-12-11 long shift (section 9.2): the on-SD filename is `3dscapture.cxi` and the program ID is `00040130000caa01` (UniqueId `0xCAA`, our own ID in the sysmodule range). One module file at a time: the Phase 1 probe and the streaming module share this ID and filename by design and must never be installed simultaneously — the probe is an instrument, the streaming module replaces it.** |
| 2 | `/3ds-capture/config.txt` | Plain-text configuration: streaming port, target frame-rate cap, JPEG quality default, which screen(s) to capture, log on/off. Read by the module at startup. If absent, the module uses built-in defaults and still runs. Human-editable in any text editor. |
| 3 | `/3ds-capture/capture.log` | **Not shipped — created at runtime, on the SD card only**, and only if logging is enabled in `config.txt`. Plain-text diagnostic log. Safe to delete at any time; the module recreates it on next boot if logging is still enabled. |

That is all. Specifically, the package places:

- No CIA anywhere (nothing is installed).
- No file in any NAND-backed location.
- No file inside any other title's folder.
- No replacement or patched copy of any stock file.
- No modification to Luma3DS's own files or config — the module uses the
  sysmodule folder exactly as Luma already provides it.

The PC viewer lives on the PC, not on the SD card, and is not part of this
list.

### 0.5 Complete removal procedure

1. Power the console off.
2. Remove the SD card and mount it on a PC (or use any SD file manager).
3. Delete `/luma/sysmodules/3dscapture.cxi`.
4. Delete the `/3ds-capture/` folder (removes `config.txt` and
   `capture.log`).
5. Reinsert the SD card and boot.

Result: Luma finds no capture module to load, no other system file was ever
touched, and the console boots exactly as it did before the package was
copied on. The no-SD variant is even simpler: power off, leave the SD card
out, boot — the module cannot load because its only copy is not present.

### 0.6 Test hardware rule

- The **first hardware target for any test package is Nate's dev unit** —
  the Mario-edition 3DS with dual IPS screens.
- **Never** Nate's red launch-day New 3DS XL daily driver. That console is
  governed by the graduation rule in section 6.3, which is stricter than
  "test it first."

---

## 1. How NTR captures — and where it is weak

Facts in this section are from research verified from live sources on
2026-12-11.

### 1.1 Mechanism

- NTR CFW is booted by **BootNTRSelector**, a user app on the HOME menu. It
  must be **launched manually after every boot**. It is not autostart.
- After launch, NTR **injects/hooks into each title process**. Capture is
  therefore per-title: NTR works from inside the running title's context.
- Its "remote play" reads the **running title's framebuffers**. The NTR 3.6.1
  changelog notes the New 3DS streaming path uses Luma3DS PA→VA memory
  mapping instead of DMA.
- Frames are **JPEG-encoded on-console** and streamed over Wi-Fi to a PC
  viewer (Snickerstream / NTRViewer). The user must **type the console's IP
  address into the PC client** by hand.
- One screen can be prioritised (a priority factor); the prioritised screen
  gets most frames, the other gets fewer.
- **No audio over Wi-Fi.** Audio is aux-cable only in classic NTR.

### 1.2 Practical performance (classic NTR)

- Roughly **30 fps class on the prioritised screen** under good Wi-Fi.
- JPEG quality is the main trade-off knob: Snickerstream's default quality is
  70; quality above ~90 kills the frame rate.

### 1.3 NTR-HR — the modern fork

NTR-HR (xzn's fork) is the current state of this route:

- **v0.3.9.0, released 2026-11-17** — actively maintained.
- Same launch model: an enhanced-mod CIA, "BootNTR Selector" with a 3.6HR
  option, **still manually launched per boot**.
- Uses **up to three cores** for encoding. The author claims **+80–120%
  frame rate vs NTR 3.6**: 60–90 fps at average quality settings
  (~18 Mbps); quality 75 → 55–75 fps; quality 90 → 40–60 fps. Tested on a
  New 2DS; New 3DS figures are ~10–15% lower. A QTM-disable option buys
  another ~10–15% on New 3DS.
- Can switch games without dropping the stream; the stream survives
  sleep/wake.
- Adds **DSP audio capture** (via NTRViewer-HR's debug window) and optional
  lossless/delta encoding modes, with its own viewer.

These numbers matter to us as a **calibration point** (see section 5.2):
they are what multi-core JPEG encoding on this CPU actually delivers in the
per-title model, where the encoder can spend cores a sysmodule cannot.

### 1.4 Where the NTR route is weak

1. **No autostart.** Every boot begins with a manual BootNTRSelector launch.
   Forget it, and there is no stream.
2. **No HOME menu before launch.** Because capture starts only after the
   launcher runs and injection happens per title, the console's own HOME
   menu and boot-to-game path are not captured as a continuous system-level
   view.
3. **Per-title fragility / game incompatibilities.** Injection into each
   title means compatibility is title-by-title. Some games are simply
   incompatible. Pokémon US/UM hang on save-load unless workarounds are
   applied (NFC patch / Rosalina input redirection). NTR-HR still needs the
   USUM workaround.
4. **Luma version-pairing friction.** The latest BootNTRSelector is
   **v2.13.7 (August 2022), unmaintained since**, and requires
   **Luma3DS v13.0+**. An older BootNTR release is explicitly flagged
   "broken with official Luma3DS" and needs the Luma3DS 3GX Loader build
   instead. Version pairing is a recurring tax on this route, not a one-off.
   Supports firmware 11.16.0.
5. **IP typed by hand.** No discovery. Every session starts with finding and
   typing the console's IP.
6. **DS / DSiWare / GBA modes are dark.** No streaming at all in those modes;
   the console drops into a compatibility mode NTR does not follow it into.
7. **Classic version unmaintained** since 2022; the maintained fork
   (NTR-HR) is described by hacks.guide as "slightly more unstable, still
   actively developed," and its multi-core encoding costs battery life.

**Lesson taken:** the encode-and-stream-over-Wi-Fi core idea is proven and
the frame rates are real. The delivery shape — manual launcher, per-title
injection, hand-typed IP — is what we are replacing.

---

## 2. How HzMod captures — and where it is weak

Facts in this section are from research verified from live sources on
2026-12-11.

### 2.1 Mechanism

- HzMod (by Sono) takes the **system-level approach**: **HorizonM.cia +
  HzLoad.cia** are installed once, and a loader starts its module at a
  **lower level than a per-title plugin** — closer to a sysmodule in spirit.
- It captures the framebuffer and **JPEG-encodes** it; the PC side is
  Snickerstream in HzMod mode.

### 2.2 Where the HzMod route is weak

1. **Performance is poor: ~3 FPS average.** hacks.guide's HzMod page warns
   of an average of ~3 FPS.
2. **Instability.** The same page warns it "can cause crashes, create
   general system instability." The wiki says it is only favourable on
   Old 3DS and explicitly **not the preferred method on New 3DS**.
3. **Dead for years.** Last releases are ~2019 era.
4. **Sketchy distribution.** Distributed as a zip via a puu.sh link, not
   GitHub releases.
5. **HIMEM variant juggling.** Setup involves multiple CIAs including a
   separate HIMEM variant for extended-memory games — the user has to know
   which variant a game needs and manage both.
6. **Safety shape rejected.** Independent of all the above: insofar as
   HzMod's shape involves installing components that replace/patch pieces
   of the OS in place, that shape is **rejected by name in section 0.2**.
   Our module is additive-only and SD-card-resident; nothing stock is
   replaced or patched.

**Lesson taken:** HzMod proves the system-level shape — a module started
lower and earlier than any title — is the right *shape*. Its execution
(performance, stability, maintenance, distribution, install shape) is what
we must not repeat.

---

## 3. Our architecture

### 3.1 Shape in one paragraph

A **tiny Luma-era sysmodule**, shipped as a single `.cxi` file in
`/luma/sysmodules/` on the SD card. Luma3DS loads custom sysmodules from
that folder at boot, so the module **starts with the console** — no launcher
app, no per-boot ritual. Because it is a sysmodule and not a per-title
plugin, it is present in the HOME menu, in system applets, and inside any
title. It captures **both screens** (top screen first in v1), JPEG-encodes
in **bounded slices**, and serves the stream on a **fixed port** to a PC
viewer. The endgame viewer is a **tab inside the existing Witness app**
(Python/tkinter); the early spike uses a minimal standalone viewer so the
transport can be proven without touching Witness.

**Existence proof for the core idea:** Rosalina — Luma's own integrated
module — can capture **both screens anywhere, including HOME**, via its
screenshot feature. A Luma-side module capturing both screens system-wide
is therefore demonstrably possible. What is *not* proven is that a
standalone `/luma/sysmodules/` CXI gets the same access Rosalina gets as a
Luma-integrated module with kernel-level help. That gap is Hard Unknown #1
(section 5.1) and it gates Phase 1.

### 3.2 Platform facts the design is built against

- **Sysmodule memory is scarce.** Sysmodules live in the small BASE/system
  memory pool — nothing like the ~64–124 MB a game process gets. Frame and
  encode buffers must be tiny, or the frame must be processed in slices so
  a full second frame never needs to be resident.
- **Service access is declared, not assumed.** Per general scene knowledge,
  services a sysmodule may use must be declared in its exheader
  service-access list. If a needed service is not declarable/grantable to a
  standalone sysmodule, the module does not get it — this is part of Hard
  Unknown #1.
- **Background CPU is limited and shared with the OS.** The game must not
  feel the module. This is a budget, enforced in section 4(d), not a hope.
- **Screens:** top 400×240, bottom 320×240.
  Raw RGB565 frame sizes: top = **192,000 bytes/frame**; both screens =
  **345,600 bytes/frame**.
- **Wi-Fi is 2.4 GHz 802.11b/g.** Realistic homebrew throughput is roughly
  **1–2.5 MB/s**. Arithmetic consequence: raw both-screens streaming caps
  out around **3–6 fps** no matter how fast the CPU is. JPEG is not an
  optimisation, it is what makes the product possible: a top-screen JPEG at
  quality 70–80 is roughly **15–40 KB/frame**, which is what makes
  30 fps-class streaming arithmetically possible inside that throughput.
- **The ARM11 has no NEON.** JPEG encode cost estimates are calibrated
  against NTR-HR's measured multi-core results (section 1.3), never
  against desktop numbers.

### 3.3 Components

**On console — the sysmodule (`3dscapture.cxi`):**

1. **Boot/init.** Starts with the console via Luma's sysmodule loading.
   Initialises lazily and defensively: if Wi-Fi services are not ready, it
   waits and retries rather than failing (see Hard Unknown #4). If anything
   in init fails, the module idles inert — a dead streamer must never be a
   broken console.
2. **Framebuffer capture.** Reads the top and bottom framebuffers. v1:
   top screen only. The physical-address discovery and safe-read mechanism
   is Hard Unknown #1; the design does not pretend it is solved.
3. **Sliced JPEG encoder.** Encodes in **scanline slices** (design target:
   32 lines per slice; a 32-line top-screen RGB565 slice is
   400 × 32 × 2 = 25,600 bytes) so that:
   - no full-frame encode buffer is required,
   - encode work is spread in bounded quanta that can yield between
     slices, keeping the module a good neighbour to the OS and the game,
   - a frame can be dropped mid-encode under load instead of backing up.
4. **Stream server.** Listens on a **fixed port** (number fixed before
   Phase 1 and recorded here; placeholder: TCP for frame data, UDP or TCP
   for discovery probes — final split decided in Phase 0, see section 5).
   Serves length-prefixed JPEG frames with screen ID, dimensions, quality,
   and a frame counter, so the viewer can detect drops instead of smearing
   them.
5. **Adaptive controller.** Watches its own encode time and send backlog.
   If it cannot hold the target rate inside budget, it steps **down** in a
   fixed order: drop bottom-screen rate first, then JPEG quality, then
   frame rate. It never steps up its CPU or memory use to chase a rate.
   Dropped frames are normal operation, not an error.

**On PC — the viewer:**

- **Spike (Phase 0):** a minimal standalone viewer. Connects, receives
  frames, displays them, shows fps/bytes-per-second. Nothing else.
- **Endgame (Phase 3):** a **tab inside the existing Witness app**
  (Python/tkinter), alongside the log-streaming Witness already does for
  the ports programme. One app on Nate's PC watches his consoles; the
  capture tab is a view inside it, not a second program to babysit.
- The viewer owns **discovery** (section 4(e)) and remembers the last-known
  console IP across runs.

### 3.4 Scope boundaries

- **In scope:** HOME menu, any native 3DS title, system applets — anywhere
  the sysmodule itself is running and native framebuffers exist.
- **Out of scope, named as such: DS / DSiWare / GBA compatibility modes.**
  In those modes the console drops into a compatibility environment; like
  NTR, this design does not follow it there. The stream is expected to go
  dark or freeze on the last native frame in those modes, and the viewer
  should say so plainly rather than pretend otherwise. This is a stated
  limitation, not a bug to be discovered later.

---

## 4. "Better" — the checklist, each item mapped to its design decision

| # | Requirement | Design decision that delivers it |
|---|---|---|
| (a) | **Autostart with the console** — no per-boot launcher ritual | Module is a `.cxi` in `/luma/sysmodules/`; Luma loads it at boot (section 3.1). There is no launcher app in the package at all. Contrast: BootNTRSelector's manual launch (section 1.4.1). |
| (b) | **Works everywhere, including the HOME menu** | Sysmodule, not a per-title plugin or injection (section 3.1). It is present before any title starts, so HOME, applets, and the boot-to-game path are captured. Contrast: NTR's per-title model (section 1.4.2). |
| (c) | **Both screens** | Capture component addresses top (400×240) and bottom (320×240) framebuffers; top first in v1, bottom added in Phase 2 with its own lower rate budget. Rosalina's screenshots prove both-screen capture is possible from a Luma-side module (section 3.1). |
| (d) | **Bounded CPU/memory cost** — games don't feel it | Hard budget in section 4.1 below: sliced encoding, a stated buffer ceiling, an average CPU ceiling on one core, adaptive step-down that sheds rate/quality instead of spending more. Contrast: NTR-HR spending up to three cores and battery to buy frame rate (section 1.3). |
| (e) | **Discovery that survives real home networks** | The fallback stack in section 4.2. Broadcast is demoted to an optional extra and is never load-bearing — this is the direct lesson of the Witness discovery failure. Contrast: NTR's hand-typed IP (section 1.4.5). |
| (f) | **Clean removal** | SD-card-only, additive-only package of exactly the files in section 0.4; removal is the delete-list + reboot in section 0.5. No installed titles, no patched stock files, nothing to uninstall. Contrast: HzMod's installed CIAs and HIMEM variants (section 2.2). |

### 4.1 The hard budget (item d, in numbers)

These are design ceilings. Exceeding one is a design change requiring this
document to be updated, not a tuning detail.

- **Memory ceiling: ≤ 1.5 MB total** for all module-owned buffers (slice
  buffers, JPEG output staging, network send buffer, log buffer) inside the
  sysmodule pool. For scale: one raw top frame is 192,000 bytes, so this
  ceiling is under eight raw top frames — and the sliced design means the
  steady-state need is far below the ceiling: two 32-line slice buffers
  (~51 KB), one JPEG staging buffer sized for a worst-case top frame at
  high quality, and a bounded send queue that drops frames rather than
  growing.
- **CPU ceiling: target ≤ 25% of one core, averaged over any 1-second
  window**, measured by the module's own encode-time accounting. The
  adaptive controller (section 3.3) enforces this by shedding frame rate,
  then quality, then the bottom screen. Short slice-level bursts are
  permitted; sustained over-budget encoding is not — the controller steps
  down instead.
- **Frame-rate posture:** target 30 fps top screen at quality ~70 when the
  budget allows; the adaptive ladder is 30 → 20 → 15 → 10 fps. A stable
  15 fps that no game can feel is a success; an unstable 40 fps that costs
  the game frames is a failure. This is deliberately the opposite trade
  from NTR-HR's.
- **Network ceiling:** the send queue is fixed-size. If Wi-Fi stalls, frames
  are dropped at the queue, never buffered into memory growth and never
  allowed to back-pressure the encoder or the game.

### 4.2 Discovery (item e) — the Witness lesson, honoured

**What happened with the Witness:** the Witness (our per-game Wi-Fi log
streamer) uses UDP broadcast beacons for PC discovery. Across every hardware
and emulator run to date, the beacons have **never been received**
(discrx = 0). Ranked suspects: (1) the PC picks the wrong egress interface
for limited broadcast; (2) the home AP does not relay broadcast to wireless
clients.

**Conclusion this design must honour: discovery must not depend on
broadcast.**

The viewer's connection sequence is a fallback stack, in this order:

1. **Last-known IP first.** The viewer remembers the console's last-known IP
   and tries it first on the fixed streaming port. On a home network with a
   stable DHCP lease or reservation, this is the common case and connects
   immediately.
2. **Unicast probe sweep.** If the last-known IP does not answer, the
   viewer sweeps the local **/24** with **unicast** probes on the fixed
   port — unicast UDP probes or TCP connects, one address at a time. The
   console listens on that fixed port and answers probes directly.
   Unicast does not depend on AP broadcast relay or on the PC's broadcast
   egress interface, which are exactly the two Witness suspects.
3. **Manual IP entry — the always-works floor.** The viewer always offers a
   plain IP field. If both automated steps fail, typing the IP (visible in
   the console's own network settings / router) connects. This floor must
   never be removed in favour of "smarter" discovery.

Broadcast beacons may exist as an **optional extra** that can short-circuit
step 1 when they happen to work. Nothing may wait on them, time out on
them, or fail because of them.

---

## 5. Hard unknowns — named honestly, each with how the roadmap retires it

### 5.1 Framebuffer access from a standalone sysmodule — THE open question

Rosalina captures both screens, but Rosalina is a **Luma-integrated module
with kernel-level help**. Whether a standalone `/luma/sysmodules/` CXI gets
the service/permission surface it needs — e.g. gsp access, the ability to
learn the framebuffers' physical addresses, and a safe way to read them
while the GPU is writing — is **not established**. Per general scene
knowledge, a sysmodule's service access is limited to what its exheader
declares and what the system grants it; whether the needed grants are
available to a third-party sysmodule is exactly what is unknown.

- **Impact if the answer is no:** the sysmodule shape as designed cannot
  capture. Fallbacks would have to be re-designed *within* the safety
  constraint (section 0) — e.g. a different Luma-supported loading surface
  that is still SD-card-only and additive-only. NAND-touching fallbacks are
  not available; they are rejected by name.
- **Retired by:** Phase 1's first task is a minimal probe module that does
  nothing but attempt framebuffer access and log what it was granted and
  what it could read. Phase 1 does not proceed past that probe on hope.

### 5.2 JPEG encode cost on the ARM11 inside a sysmodule's CPU budget

The ARM11 has no NEON. NTR-HR's numbers (60–90 fps at average quality) are
achieved with **up to three cores** in a per-title context. A sysmodule
budgeted at ≤25% of one core (section 4.1) is a completely different
regime, and honest extrapolation from NTR-HR says the achievable rate at
quality 70–80 inside that budget is **unknown** — plausibly in the
10–30 fps range for the top screen, but that is an estimate, not a
measurement.

- **Retired by:** Phase 0 measures single-threaded sliced JPEG encode cost
  for real 400×240 frames in ordinary homebrew, giving a per-slice cost
  figure to extrapolate from; Phase 2 re-measures inside the sysmodule and
  sets the adaptive ladder from measurements, not from this document.

### 5.3 The sysmodule memory ceiling vs frame/encode buffers

The BASE/system pool available to a custom sysmodule is small, and its exact
usable size for a Luma-loaded third-party CXI is, per general scene
knowledge, not a number we can state confidently from documentation alone.
The 1.5 MB budget in section 4.1 is chosen to be defensible, but whether the
pool comfortably grants even that — alongside the stock sysmodules already
resident — is unknown until measured.

- **Retired by:** the Phase 1 probe module also reports the memory it can
  actually allocate and what remains; the budget in section 4.1 is then
  revised to a measured number (down if necessary — the sliced design
  tolerates a much smaller ceiling).

### 5.4 Wi-Fi availability and timing

Whether the Wi-Fi (`soc`) service is usable by our module early enough —
and what the module should do between boot and Wi-Fi readiness (a user can
be in the HOME menu before networking is up; per general scene knowledge,
service availability during boot is staged) — is unknown in detail.

- **Design posture (already decided):** the module must be fully inert and
  harmless until networking is available; it retries with backoff; capture
  without a connected viewer costs nothing because encoding only runs when
  a viewer is connected and requesting frames.
- **Retired by:** Phase 1 logging of service-availability timing on the dev
  unit across cold boot, wake-from-sleep, and game-switch cases. NTR-HR's
  stream surviving sleep/wake and game switches is the behaviour bar.

### 5.5 Coexistence — Rosalina and core-hungry games

Two coexistence questions: (1) Rosalina is itself a Luma module with its own
features and input shortcuts — our module must not fight it for services,
memory, or CPU. (2) Extended-memory / core-hungry titles already pressure
the same pools we draw from; HzMod needed a separate HIMEM variant for such
games, which is evidence this pressure is real. Our answer must be the
adaptive budget (shed our own rate to zero if necessary), **not** a second
variant — variant juggling is one of the HzMod weaknesses we are rejecting.

- **Retired by:** Phase 2 testing specifically against an extended-memory
  title and with Rosalina features exercised during a stream, on the dev
  unit.

---

## 6. Roadmap

Every phase inherits section 0 in full: SD-card only, zero NAND writes, the
file list in section 0.4, and the removal property in section 0.5. A phase
that cannot meet the safety property does not ship, in any form.

### Phase 0 — Spike: prove grab + transport + viewer (NOT the sysmodule)

- An ordinary homebrew app grabs frames from **its own running screen** and
  sends them to the minimal standalone PC viewer over Wi-Fi.
- This proves: frame-grab mechanics, the wire format, JPEG encode cost on
  the real CPU (retires the first half of Unknown 5.2), and the viewer.
- It explicitly does **not** prove the sysmodule, autostart, or capturing
  anything outside the spike app itself. Nobody should describe Phase 0 as
  "streaming works."
- The discovery fallback stack (section 4.2) is implemented in the viewer
  from this phase onward — it is viewer-side and needs no console module.

### Phase 1 — Sysmodule: top screen, low rate, dev unit only

- First task: the **probe module** (retires Unknowns 5.1, 5.3, and the
  timing part of 5.4). If framebuffer access is not granted to a standalone
  sysmodule, Phase 1 stops here and the design is revisited under section 0.
- Then: a sysmodule capturing the **top screen only**, at a deliberately low
  rate (5–10 fps, raw or lightly compressed if that is what the budget
  allows), streaming to the standalone viewer.
- Includes the NAND-write audit from section 0.3: the module's service and
  file access is reviewed and confirmed to contain **no NAND write path**
  before the package touches hardware.
- **Hardware: Nate's Mario-edition dev unit (dual IPS) only.** (Section 0.6.)
- Exit criteria: autostart on boot, HOME menu visible in the viewer, top
  screen streaming at the low target rate, removal procedure (section 0.5)
  performed and verified to return a stock boot.

### Phase 2 — JPEG, both screens, adaptive quality/fps

- Sliced JPEG encoding in the sysmodule; measured encode costs set the real
  numbers behind section 4.1.
- Bottom screen added, on its own lower rate budget.
- Adaptive controller live: rate/quality/screen step-down under load.
- Coexistence testing (Unknown 5.5): extended-memory title, Rosalina active
  during stream, sleep/wake, game switching without stream death.
- Hardware: dev unit only.

### Phase 3 — Discovery polish + Witness becomes the viewer

- The capture view becomes a **tab in the Witness app** (Python/tkinter);
  the standalone viewer is retired.
- Discovery stack polished: last-known-IP persistence, /24 unicast sweep
  speed and UX, manual entry always present.
- Soak testing on the dev unit: long sessions, many game switches, HOME ↔
  title transitions, removal and re-install cycles.

### Phase 4 — Stretch: audio

- DSP audio capture streamed to the viewer, following the precedent that
  NTR-HR set (DSP audio via its viewer's debug window). Classic NTR never
  did audio over Wi-Fi (aux only), so this is strictly a stretch goal.
- Only attempted if Phases 1–3 are stable inside budget. Audio must fit the
  same CPU/memory ceilings or it does not ship.

### 6.3 The graduation gate — dev unit → daily driver

**Nate's rule (2026-12-11):** his red launch-day New 3DS XL — his daily
driver and favourite console — only ever receives **(a) well-tested, proven
things, or (b) multiplayer-test-related stuff. Nothing experimental, ever.**

Applied to this project, as a **formal gate**:

- The streamer is developed and proven on the **Mario-edition dev unit**
  through Phases 0–3. No phase of development is packaged for the red XL.
- The streamer may only be packaged for the red XL **after all** of the
  following are true, demonstrated on the dev unit:
  1. **Stable across real use** — sustained streaming through HOME, applets,
     and a representative set of titles, including extended-memory titles,
     sleep/wake, and game switches, without crashes or system instability
     attributable to the module.
  2. **Safety property verified in practice** — the module has been shown,
     not just designed, to write nothing to NAND, and its runtime behaviour
     matches the file list in section 0.4 exactly.
  3. **Clean removal demonstrated** — the section 0.5 procedure has been
     performed on the dev unit and the console verified to boot stock with
     no trace afterwards.
- Passing this gate is a decision point for Nate, not an automatic step.
  Until Nate says the streamer has graduated, the red XL does not receive
  it — full stop.

---

## 7. What we are deliberately NOT doing

1. **No per-title plugins or injection.** That is NTR's model and the source
   of its per-game incompatibility list. One system-level module, present
   everywhere, or nothing.
2. **No broadcast-dependent discovery.** Broadcast beacons are, at most, an
   optional shortcut. The Witness already paid for this lesson (discrx = 0
   on every run); we are not paying for it again.
3. **No touching or replacing stock system modules.** No patched stock
   components, no replacement OS pieces, no installed system titles, no
   custom FIRM, no ctrnand-resident loader — the full rejected list is in
   section 0.2 and it is binding. Our module is **additive-only**: one new
   file in a folder Luma already scans, plus its own config/log folder.
4. **No HIMEM-style variants.** One module, one package. Memory pressure is
   answered by the adaptive budget shedding our own work, never by asking
   the user to juggle builds per game.
5. **No hand-typed IP as the primary flow.** Manual entry exists as the
   always-works floor (section 4.2), not as the experience.
6. **No chasing NTR-HR's frame rates with the game's cores.** Our budget
   (section 4.1) caps us at a fraction of one core on purpose. A stream the
   game cannot feel beats a faster stream it can.
7. **No DS / DSiWare / GBA mode support, and no pretending otherwise.**
   Named out of scope in section 3.4.
8. **No shipping NTR, NTR-HR, or HzMod** in any form. They are references.
   The deliverable is our own module, built to this design, under
   section 0's safety constraint.

---

## 8. Testing & tooling

Nate, 2026-12-11: "if there is no tool for testing that stuff im sure you
can make one quick." There is no emulator path for sysmodules, and that
is not treated as a wall. The tooling below exists so that everything
downstream of the one genuinely unproven link is proven on a PC first:

**The goal: on test day, the only unproven link is the framebuffer
capture hook itself.** Everything after it — the wire format, the
viewer's parsing, rotation and colour conversion, discovery, the
package's safety properties — is pre-proven by tooling, so a failed
hardware run points at the hook, not at the whole chain.

All tooling follows the viewer's rule: **Python 3, standard library
only, no pip.** The tools live in `tools/` alongside this design; they
are PC-side only and touch no console anything.

### 8.1 The console simulator (`tools/console_simulator.py`)

A PC-side fake console speaking the stream protocol (WCF1) exactly as
the spike lane defined it: a TCP server on **port 39733**, each frame a
20-byte little-endian header (magic `WCF1`, width 400, height 240,
format 1 = BGR8-rotated, payload length 288,000) followed by the raw
top-screen payload in the framebuffer's native rotated BGR8 layout.

- It streams **synthetic animated frames** — the same test pattern the
  spike console app draws (8 colour bars, a sweeping white bar, a
  bouncing box, and a frame counter as 16 block bits along the bottom)
  — generated directly in the native format, at a configurable frame
  rate (`--fps`, default 10). It logs each connection and the frames
  sent to it.
- Because the viewer's unicast `--probe` discovery is just TCP connect
  attempts on port 39733, the real viewer finds and connects to the
  simulator **exactly as it would to hardware** — no viewer changes, no
  special test mode. Viewer connection handling, discovery, protocol
  parsing, rotation/colour conversion, frame-rate and quality logic
  are therefore fully proven on PC before any console is involved.
- `--selftest` starts the simulator on localhost, connects a raw
  socket client, reads back frames, and verifies the magic, the
  dimensions, the payload lengths, and that the frame counter decoded
  out of the payload itself advances by one each frame. Measured on
  this machine (2026-12-11): `PASS selftest frames=12 dims=400x240
  fmt=1 payload=288000 counters=0..11 advancing_by=1`. A cross-check
  with the spike viewer's own parsing code reading simulator frames on
  port 39733 also passes, with spot-checked colours correct.

What the simulator does **not** prove: anything on the console side of
the socket. It is a stand-in for a console that does not exist yet in
the loop, and it is honest about that — see the goal above.

### 8.2 The package safety verifier (`tools/verify_package.py`)

Section 0's constraint — SD-card only, zero NAND writes, removal is a
complete delete-list — is checked **mechanically**, not by eyeballing a
zip before it ships. Usage:

```
python3 tools/verify_package.py <package-dir-or-zip>
```

Exit code 0 is PASS, 1 is FAIL, and every violation is named in the
report. From Test Package #1 onward, every package carries two
plain-text files at its root: **PLACEMENT.txt** (every file the package
puts on the SD card, as SD-relative paths, one per line) and
**REMOVAL.txt** (the delete-list). The verifier checks:

- **(a) Placement is exact.** The set of files actually in the package
  (the SD-payload portion — everything except the PLACEMENT.txt /
  REMOVAL.txt metadata themselves) matches PLACEMENT.txt exactly:
  nothing placed that is not listed, nothing listed that is not placed.
- **(b) Removal is complete.** REMOVAL.txt is an exact mirror of
  PLACEMENT.txt, plus any runtime-created files this design declares
  (e.g. `/3ds-capture/capture.log`, section 0.4 item 3 — created on the
  SD card at runtime, never shipped, but it must be on the delete-list
  or removal leaves a trace). Extras are allowed only when declared,
  via `--allow-extra <path>` or a `# extra-allowed: <path>` comment
  line in REMOVAL.txt; a declared extra missing from REMOVAL.txt is
  itself a violation.
- **(c) Paths stay on the SD card, in our folders.** Every placed path
  must be SD-relative and under an allowed root only — `3ds/`, `luma/`,
  `3ds-capture/` — with no absolute paths and no `..` escapes.
- **(d) No NAND / system references.** No placed path and no text-file
  content in the package may reference NAND or system locations. The
  denylist is explicit in the tool's code and echoed in its report:
  `nand`, `ctrnand`, `twlnand`, `firm0`, `firm1`, `boot9strap`, the
  "Nintendo 3DS" title-install tree, title-ID-shaped install paths
  (`title/<title-id>`, bare `0004...` title IDs), and the `dbs/` /
  `extdata/` title-database trees.

`--selftest` builds two fixture packages in a scratch directory — one
clean (expected PASS, checked as both a directory and a .zip) and one
with a planted violation of each class (a)–(d) (expected FAIL, with
every class named in the report). Measured on this machine
(2026-12-11): the clean fixture passes both ways; the planted fixture
fails with 19 named violations covering all four classes; the
selftest itself prints PASS.

**Honest limit:** the verifier proves file-set facts — what is in the
package, where it lands, what removal deletes, what the package's text
says. It cannot prove the shipped code performs no NAND writes at
runtime. That remains the code-audit obligation in section 0.3, and
the verifier does not pretend to discharge it.

### 8.3 The module self-test requirement

The real sysmodule must testify about itself. **On boot, the module
logs its own health to an SD-card log file** (the `capture.log` of
section 0.4): capture-hook status (what framebuffer access it was
granted and what it could read — the Phase 1 probe of section 5.1,
made permanent), encode timing, and network state (services up,
listening, client connected or not). The test card tells Nate to send
that log back, so a hardware test returns evidence **even if the
picture fails** — a black viewer plus a log that says "hook granted,
encode 4 ms, no client" is a diagnosis, not a shrug.

The Phase 0 spike implements the same idea in miniature: the spike app
reports its state on its bottom screen and in `spike.log`-style output,
and the viewer's `--selftest` produces a measured PASS line with a
checksum, not an impression. Every phase inherits this: if a run
cannot produce its own evidence, the run did not finish.

---

## 9. Long-shift update — 2026-12-11 (design deepened, modules built)

A ~5.5-hour crewed shift (20 lanes) designed, implemented, and tested
against this document. The full record is `SHIFT-REPORT.md` in this
folder; this section records only what changes or pins the design.
Everything in sections 0–8 stands unless this section says otherwise.

### 9.1 The stream protocol is pinned: WCF2

`lanes/design-protocol/PROTOCOL.md` is the normative spec (25 decisions
logged in its companion DECISIONS.md). Headlines: one complete baseline
JPEG per frame per screen (32-line slices are an encode-side mechanism,
never on the wire); a 32-byte header (per-screen frame counters consumed
at capture-begin, so gaps are drops; payload CRC-32 — a CRC failure
drops one frame, a header failure closes and rediscovers); a six-rung
adaptive ladder R0–R5 with sessions starting at R2 and governor rules
that make oscillation unreachable; discovery exactly per section 4.2's
stack (UDP probe on 39734 per the pinned `WCFP?`/`WCFP!` format;
last-known IP persisted only after the first CRC-valid frame). The
simulator (`lanes/simulator-v2/`) emits WCF2 through the *same*
libjpeg-turbo 3.1.3 encoder the console uses — byte-identical output
on the encoder lane's reference frame — so PC-side testing is against
the real wire format, not an approximation.

### 9.2 Module identity (discharges the section 0.4 placeholder)

Program ID `00040130000caa01` (UniqueId `0xCAA`), on-SD filename
`3dscapture.cxi`. The Phase 1 probe ships under this identity in Test
Package #3; the streaming module carries the same identity and replaces
the probe when it ships. They are never installed at the same time
(Test Card #3 says so, in bold).

### 9.3 Memory: the design tables under-counted the network stack

Both design memory accountings (597 KB protocol arena; 763 KiB
architecture map) omitted the `soc` service context, which measures
**524,288 B**. The streaming module as built totals **1,380,896 B**
against the 1,572,864 B ceiling — inside budget, but with ~192 KB of
headroom, not the ~50% the tables suggested. Consequences: (a) the
section 4.1 ceiling stands, but any future buffer addition must be
funded by a named cut; (b) the probe's §5.3 pool measurement on hardware
is now doubly load-bearing — if the real pool grants less than the
module's total, the cut order in the architecture doc applies and the
soc context is the first place to interrogate (smaller socket buffers
are a config-level lever).

### 9.4 Chroma subsampling: an open Phase 2 decision

The protocol pins 4:2:0. The encoder lane measured that 4:2:0 caps
fidelity on saturated colour edges (spike pattern PSNR 29.1 dB) where
4:4:4 reaches 41.0 dB for ~+35% bytes **on that spike scene**;
**averaged over all six measured scenes, the byte cost of 4:4:4 is
+25% at q70 / +26% at q85**, while photographic content is
nearly indifferent. Screen content is edge-heavy, so 4:4:4 is a serious
Phase 2 default candidate. It is **not** adopted silently: switching is
a protocol change (colour_format field) and a Phase 2 decision for
Nate, informed by the dev-unit runs' real encoded sizes.

> **Correction — 2026-12-13 (Shift 6, DOCFIX; factual only, no
> decision changed):** this section originally quoted the spike
> scene's ~+35% byte figure as if it were the general cost of 4:4:4.
> The measured 6-scene average in `lanes/s2-chroma/numbers.md` is
> +25% at q70 / +26% at q85 (+35% is spike-only; the worst scene is
> +41%, game-platform at q85). The paragraph above is corrected in
> place; the pinned 4:2:0 default and the Phase 2 decision status
> are unchanged.

### 9.5 Safety: audit status and one new standing control point

The section 0.3 code audit is **signed clean for every console-side
tree** (spikes, encoder wrapper, buildchain hello, probe module,
streaming module — `lanes/code-audit/AUDIT-1.md`, rounds 1–2). Both
modules' exheaders were verified from the built binaries: services are
exactly as designed (probe: `srv:`, `gsp::Gpu`, `fs:USER`, `soc:U`;
stream: `srv:`, `fs:USER`, `soc:U`) and FS access is `0x8080` —
Direct SDMC only.

**New standing control point (from audit open item 4-A, now closed):**
libctru's weak `__appInit` runs *before* `main()` in sysmodule builds
and unconditionally attempts `aptInit`/`hidInit` (APT:S/A/U,
hid:USER/SPVR), ignoring results. Under our exheaders those attempts
are denied and harmless — but **no future exheader for this project
may grant APT or hid services**, because granting them would silently
activate that CRT path. The denial behaviour itself is established
from exheaders + disassembly; the probe's hardware run is its first
empirical test.

### 9.6 What exists now (all PC-side proven; nothing hardware-proven yet)

- **Build chain:** makerom/ctrtool vendored; a sysmodule CXI builds
  end-to-end on this machine (`lanes/buildchain/`).
- **Probe module** (Phase 1): implements the PROBE-PLAN sequence
  (section 5.1's retirement path) — service grants, framebuffer
  register read, sanity checks, GX-transfer read into its own buffer,
  liveness, pool measurement, soc timing — logging every attempt to
  `sdmc:/3ds-capture/capture.log`. Packaged as **Test Package #3**.
- **Streaming module:** everything real except capture (synthetic
  patterns behind `capture.h`): config, self-test log, WCF2 server,
  adaptive governor, discovery responder. **Built and verified, not
  packaged** — it ships after the probe's verdict, per section 9.2.
- **Spike #2 (full):** both screens, JPEG/WCF2, discovery — packaged
  as **Test Package #2**.
- **PC side:** the Witness app (v4.1) has its Capture tab (WCF2
  receiver + §4.2 discovery + a pure-Python JPEG decoder measured at
  ~150–390 ms per 400×240 frame — a working ~2–3 fps display for real
  content, shed-and-counted by design); the standalone WCF2 viewer and
  the WCF2 simulator cover the fast-decode path via Pillow.
- **Packages #2 and #3** both pass the hardened package verifier
  (v2, checks (a)–(f) incl. binary string scan) as directory and zip.
- An independent verification lane re-checked every headline claim of
  the shift (hashes, exheaders, selftests, package gates, Witness
  169/169): **zero disagreements**.

### 9.7 What still waits on hardware (the unproven list, kept separate)

1. Whether a standalone sysmodule is granted framebuffer access at all
   (Unknown 5.1) — Test Package #3's probe run answers it, with the
   O1–O9 decision tree already written.
2. Real ARM11 JPEG encode cost inside the budget (Unknown 5.2) —
   Spike #2's `spike2.log` gives the first numbers.
3. The real sysmodule pool size (Unknown 5.3, now sharper per 9.3).
4. soc timing/behaviour in a sysmodule at boot (Unknown 5.4).
5. Bottom-framebuffer rotation on real hardware; discovery on Nate's
   real LAN (the Witness's broadcast failure was on this network —
   the unicast stack is the designed answer, unproven there).
6. The `__appInit` denial behaviour (9.5) on a real boot.

**Next hardware steps, in order:** (1) Test Package #3 (probe) on the
dev unit — send back `capture.log`; (2) Test Package #2 (Spike #2) on
the dev unit — send back `spike2.log` + one-line verdict; (3) Phase 1
proceeds or stops per the probe's outcome branch. The red XL remains
behind the section 6.3 graduation gate throughout.

### 9.8 Shift 2 update — 2026-12-11 (design-level changes, pointers only)

Shift 2 changed design-level behaviour in five places; the lane
records are the authority, this subsection only points at them:

- **Governor is now queue-metric-driven, with a send-latency signal.**
  Decision logic lives in a pure `governor.c`; all PROTOCOL §5.3
  triggers plus a real send-latency metric (enqueue→fully-sent,
  trailing-1 s mean: >200 ms hard / >100 ms soft step-down) feed it.
  Record: `lanes/s2-module/STREAM2-CHANGES.md`.
- **Discovery version aligned to 2; persistence is identity-gated.**
  Version 2 everywhere (DECISIONS **D26**); a bare TCP connect is a
  hint only and last-known persists only behind a valid discovery
  reply or a CRC-valid WCF2 frame (DECISIONS **D27**). Records:
  `lanes/s2-align-v2/ALIGN-V2.md`, `lanes/s2-fix-persist/PERSIST.md`.
- **Config parser has strict semantics.** Strict integer parsing
  (optional sign, digits, blanks only; anything else → warn + keep
  previous/default) replaces bare `atoi`-style acceptance; out-of-range
  behaviour per ARCHITECTURE §5 as corrected in Shift 2. Records:
  `lanes/s2-hardening/HARDENING.md`, `lanes/s2-config/CONFIG-TESTS.md`.
- **The 4:4:4 (chroma) decision is still Nate's.** The pinned default
  stays 4:2:0; what exists is the encoder wrapper's boolean 4:4:4
  open (`jslice_open_ex`) and the host-proven patch + simulator A/B
  path in `lanes/s2-chroma-prep/CHROMA-PREP.md` — the shipped module
  is **not** wired for it: it has no `chroma` config key, `encode.c`
  calls `jslice_open` (never the 4:4:4 open) and `wire.c` hard-codes
  `colour_format=0`, and no receiver accepts `colour_format=1` yet.
  Enabling it is a small code lane, not a flip — nothing adopted
  silently.
  > **Correction — 2026-12-13 (Shift 6, DOCFIX; factual only, no
  > decision changed):** this bullet originally said 4:4:4 support
  > was "built and host-proven behind a switch … ready to flip."
  > That overstated the shipped module's readiness, as verified
  > against `module-stream/source/` and the receivers (record:
  > `lanes/s6-docfix/DOC-FIX.md`). The bullet above is corrected in
  > place; the pinned 4:2:0 default is unchanged.
- **Audio: feasibility verdict + Package #4.** DSP audio is
  **FEASIBLE-WITH-CONDITIONS**, the open condition being whether a
  sysmodule can tap DSP output read-only without owning it
  (`lanes/s2-audio/AUDIO-FEASIBILITY.md`). Test Package #4
  (`test-package-4/TEST-CARD-04.md`) is the dev-unit probe that
  retires that question; no protocol change is made for audio.

---

## 10. The competitive matrix — what "better than every other way" means, in numbers (Shift 2, 2026-12-11)

Nate's sharpened mandate (2026-12-11): this streamer must be **"better
than all other ways to get the 3DS to a PC screen."** This section makes
that sentence falsifiable. Every existing route is scored on nine axes;
for each axis this section states **who wins today**, **our target** (a
number or a countable property, never an adjective), and **how it gets
proven** (which probe run, hardware test, or PC-side measurement). The
full research — every source fetched, every disagreement, every range —
is in `lanes/s2-matrix/MATRIX-RESEARCH.md`; rival numbers below carry
their source tags [S1–S13] from that file.

**The honesty rule, applied throughout:** where a wired board wins an
axis permanently, this section says so plainly and defines our win as
the best possible *wireless* result on that axis. A matrix that pretends
otherwise would be marketing, not design.

**Our current standing, stated once for the whole section:** the probe
has **not run yet**; nothing in this project has run on any console
(section 9.7, SHIFT-REPORT section 4). Everything labelled "ours" below
is a target. What *is* proven is PC-side only (SHIFT-REPORT section 1):
the WCF2 protocol and simulator, the discovery stack's selftest
(last-known 0.00 s, sweep 0.22 s, probe 0.06 s — localhost figures), the
encoder's host-side sizes and PSNR, and the Witness Capture tab
(169/169 selftest) — whose pure-Python decoder, at ~150–390 ms per
frame, is today our single largest measured bottleneck (see 10.3).

### 10.1 The rivals in one paragraph each

- **NTR CFW 3.6 (classic).** BootNTR Selector launched by hand after
  every boot; per-title injection; JPEG over Wi-Fi to NTR Viewer /
  kit-kat / Snickerstream; IP typed by hand. ~25–40 fps on the
  prioritised screen (range: section 1.2's ~30 fps research vs the
  ~27–50 fps derived from NTR-HR's +80–120% claim [S1]); unmaintained
  since 2022.
- **NTR-HR (xzn, v0.3.9.0, 2026-11-17).** Same launch shape. Author
  claims 60–90 fps at average quality (~18 Mbps), q75 → 55–75 fps,
  q90 → 40–60 fps — on New 2DS, under a dedicated 2.4 GHz AP, using
  **up to three cores** [S1][S2]. Adds lossless/delta modes and, since
  v0.3.8.0, DSP audio capture via NTRViewer-HR [S2]. hacks.guide calls
  it "slightly more unstable, still actively developed" [S3].
- **HzMod.** System-level shape (the one we share), ~3 fps average,
  crash/instability warnings, HIMEM variant juggling, dead since ~2019
  [S4].
- **Wired boards (Loopy / Katsukity class).** A board physically
  installed inside the console taps the display signal and sends it
  over USB: constant 60 fps, uncompressed, both screens, synced audio
  on current boards, zero console CPU, works in DS/GBA modes too
  [S8][S10][S11]. The price is the mod itself: soldered/shipped,
  model-specific, not removable by deleting files — the opposite of
  section 0.

### 10.2 The matrix

| Axis | NTR 3.6 | NTR-HR | HzMod | Wired | **Winner today** |
|---|---|---|---|---|---|
| Frame rate | ~25–40 fps prioritised [S1-derived] | 60–90 fps claimed (avg q) [S1] | ~3 fps [S4] | 60 fps constant [S11] | **NTR-HR** (wireless) / wired (absolute, at native rate) |
| Latency | unmeasured | unmeasured ("almost no delay" anecdotes [S7]) | unmeasured | 1–2 frames @120 Hz display-side [S8] | **Wired** — the only measured number on the axis |
| Image quality | JPEG only, q≤~90 practical [S5] | JPEG + delta + lossless modes [S12] | JPEG | Uncompressed, pixel-exact [S11] | **Wired**; NTR-HR best wireless |
| Both screens | Yes, priority-factor asymmetric [S6] | Yes (+800 px full-width) [S2] | Top-streamed in practice [S4] | Yes, full rate both | **Wired** |
| Setup friction (per session) | 6 steps, incl. typing IP | 6 steps, incl. typing IP | 5–6 steps, incl. typing IP | 2 steps (but a hardware mod first) | **Wired** per session; all wireless routes lose to it |
| Discovery | None — IP hunt + type [S3] | None — type IP [S2] | None — type IP [S4] | N/A (USB enumerates) | **Wired** by construction; **no wireless route has any** |
| Stability | Per-title incompatibilities [S1] | Game-switch-safe; "slightly more unstable" [S3] | Crashes/instability warned [S4] | Any software, any firmware [S11] | **Wired** |
| Cost to the game | Unquantified slowdowns reported | Up to 3 cores + battery; user-managed thread priority [S1][S2] | ~3 fps implies heavy cost | **Zero** (electrical tap) | **Wired, permanently** |
| Audio | AUX cable only [S3] | DSP capture (2026-09+); CSND experimental [S2] | AUX only [S3] | USB audio (current boards) [S8] | **Wired / NTR-HR** |

### 10.3 Axis by axis: our target, and how it gets proven

**(1) Frame rate.** *Winner today: NTR-HR.* **Our target: sustain rung
R0 — 30 fps top / 10 fps bottom at q80 — for a full 30-minute session,
inside the section 4.1 budget (≤25% of one core); floor guarantee R5
(10 fps top) never breached by the governor.**

> **Status note — 2026-12-11 (Shift 2, DOC-FIX; appended, target not
> rewritten):** the R0 target above **stands as the goal**, but its
> current status is **ASPIRATIONAL pending Spike #2 calibration**.
> The G1 ladder model (`lanes/s2-ladder-model/ANALYSIS.md`) shows R0
> is sustainable in-budget only if the ARM11 encode factor is
> **≤3.1**; at every modelled factor **≥5** the honest expectation is
> **R4–R5-class** service in 4:2:0. Spike #2's timings collapse that
> factor to a measured number (`lanes/s2-ladder-model/CALIBRATION.md`);
> until then, no plan or report should quote R0 as the expected
> steady state. We do **not** claim
NTR-HR's 60–90: those numbers are bought with three cores and battery,
which section 7.6 forbids us to spend. Our win on this axis is
*fps the game cannot feel*, and the matrix scores raw fps for NTR-HR
honestly. *Proof:* Spike #2's `spike2.log` encode timings (first
numbers), then the streaming module's own per-second rung/drop log on
the dev unit over the 30-minute soak (10.3(7)); PC-side, the viewer's
received-fps counter per screen (PROTOCOL section 8).

**(2) Latency.** *Winner today: wired, permanently.* A USB board's
1–2 frames at 120 Hz [S8] is roughly 8–17 ms of display-side delay; no
wireless JPEG pipeline on 802.11g will match that, and this design does
not pretend otherwise. **Our win is best-possible-wireless, defined as:
median glass-to-glass ≤100 ms, p95 ≤150 ms** (≈3 frames at 30 fps),
**and the first published measurement of it** — no wireless rival has
ever published one (research section 3.2: the field is anecdotes from
"almost no delay" to "noticeable"). *Proof:* (a) PC-side — viewer
arrival-to-display timing per frame (median/p95 over 60 s), which
requires the fast decoder path, not the current ~150–390 ms
pure-Python one; (b) hardware — a filmed test: console and PC screen in
one frame of a ≥240 fps camera, the spike's frame-counter pattern as
the sync signal, delay read in frames. Console-side `capture_tick_ms`
(PROTOCOL section 2.3) separates capture-to-send from network+decode.

**(3) Image quality.** *Winner today: wired (uncompressed); NTR-HR
best wireless (lossless mode).* **Our target: at R0, PSNR ≥40 dB on the
encoder lane's reference pattern and no visible chroma bleed on
text edges — which, on measured host data, means deciding 4:4:4
(41.0 dB) over the currently pinned 4:2:0 (29.1 dB) for screen
content** (section 9.4; the decision is Nate's, Phase 2, informed by
Gap Task G4). Lossless is explicitly *not* targeted: at ~18 Mbps it is
a dedicated-AP party trick [S1], not a home-network posture.
*Proof:* the encoder host-test harness that already produced the
29.1 / 41.0 dB figures, re-run per candidate setting; on hardware, a
side-by-side capture of the text-heavy test pattern via Spike #2.

**(4) Both screens.** *Winner today: wired (full rate, both, always).*
**Our target: both screens live simultaneously at native resolution in
one viewer window, top 30 fps + bottom 10 fps at R0, bottom never
starved below its rung rate for more than 5 consecutive seconds** —
no priority-factor trade where one screen is quietly sacrificed
[S6]. *Proof:* dev-unit run with the viewer's per-screen fps and
counter-gap stats (PROTOCOL section 2.5) logged for both screens over
the soak; simulator v2 already emits both screens PC-side.

**(5) Setup friction.** *Winner today: wired per session (2 steps) —
after a hardware mod.* Counting rule: one step = one discrete user
action, console off → picture on PC (research section 3.1: NTR/HR 6
steps incl. IP hunt amortised out and typing in; HzMod 5–6). **Our
target: 2 steps per session — (1) power on the console, (2) open the
Witness Capture tab — with zero console-side actions after boot and
zero typing, and picture within 60 s of console power-on.** One-time
setup is 3 files copied to SD (section 0.4) vs wired's soldered board
and NTR's ~14-step CIA install. *Proof:* counted live on the dev unit
during the Phase 1 exit test (section 6), stopwatch from power button
to first CRC-valid frame in the viewer; the count and the time go in
the test report, not adjectives.

**(6) Discovery.** *Winner today: wired by construction (USB just
enumerates); every wireless rival scores zero — there is nothing to
beat, only a field to take.* **Our target: the viewer finds the
console with no IP typed in 3 of 3 trials — (a) unchanged IP,
(b) console moved to a new IP in the same /24, (c) PC with two active
interfaces — in ≤12 s worst case** (PROTOCOL section 6.6's bound).
*Proof:* PC-side discovery selftest already passes 4/4 on localhost
(last-known 0.00 s, sweep 0.22 s); the same three trials re-run on
Nate's real LAN against the dev unit — the network where broadcast
discovery scored discrx = 0 (section 4.2), which is exactly why the
stack is unicast.

**(7) Stability.** *Winner today: wired.* **Our target: a 60-minute
dev-unit soak — HOME → title → 10 game switches → 3 sleep/wake cycles
→ HOME — with zero console crashes attributable to the module, zero
stream deaths that require a console reboot (viewer auto-reconnects
per PROTOCOL section 6.4.5), and the module inert-harmless on every
induced failure** (section 3.3). This is also graduation-gate evidence
(section 6.3). *Proof:* the soak run itself, scored from the module's
SD log + the viewer's disconnect/drop counters; the PC half is
rehearsable today against simulator v2.

**(8) Performance cost to the game.** *Winner today: wired,
permanently — its cost is zero and ours cannot be.* **Our win is the
lowest *measured* wireless cost, defined as: module `cpu_frac` ≤0.25
over any 1-second window (section 4.1, self-reported in the log) AND
game frame-time delta ≤5% streaming-on vs streaming-off on a named
repeatable in-game timing loop at R2, ≤10% at R0.** Contrast NTR-HR:
up to three cores, reduced battery life, and a user-facing thread-
priority knob for when it makes games crackle [S1][S2] — cost as a
lifestyle, not a budget. *Proof:* the module's own telemetry (Gap Task
G6 defines the benchmark card) plus the game's fps readout in both
states; no rival publishes this number either — ours will be in the log
Nate already sends back.

**(9) Audio.** *Winners today: wired (USB audio) and NTR-HR (DSP
capture since 2026-09 — the hacks.guide "AUX only" line is stale for
the fork [S1][S2][S3]).* **We currently have no audio at all: WCF2 has
no audio channel, and audio is Phase 4 stretch (section 6). Our
target, if Phase 4 is attempted: stereo DSP audio in the same viewer
session, no AUX cable, A/V offset ≤40 ms, inside the existing
CPU/memory ceilings — or it does not ship (section 6, Phase 4).**
*Proof:* none exists yet; Gap Task G7 is the design lane that decides
whether this target is reachable inside the section 9.3 headroom
(~192 KB). Until then this axis is scored against us, plainly.

### 10.4 The scoreboard, honestly

Axes we are positioned to **win outright** once the targets are proven:
setup friction (tied with wired per session, won on install + no mod),
discovery (no wireless rival competes), both-screens-at-budget,
cost-to-the-game *among wireless routes*, and system-level coverage
(HOME menu, applets, every title — the NTR routes' per-title model
cannot follow). Axes **wired wins permanently**: raw latency, raw
image fidelity, zero game cost, and DS/DSiWare/GBA coverage (our
section 3.4 exclusion stands; Gap Task G8 makes the viewer at least
*say so plainly* instead of going dark like every rival). Axes where
**NTR-HR beats us today and the gap is named**: raw frame rate
(deliberate — section 7.6) and audio (Gap Task G7). "Better than all
other ways" therefore means, precisely: **the best wireless route on
every axis wireless can contest, with the wired-only axes named as
wired-only** — and every claim in this section is one named test away
from being a number instead of a target.

### 10.5 Gap tasks

The axes where we are not yet positioned to hit the targets above are
turned into one-lane tasks at the end of
`lanes/s2-matrix/MATRIX-RESEARCH.md` (G1–G8: measured ladder, viewer
fast-decode + latency readout, glass-to-glass test card, 4:4:4
decision pack, soak harness, game-cost benchmark, audio design lane,
DS-mode viewer state). They feed the coordinator's backlog; none of
them changes code or this document's budgets by itself.


### 9.9 Shift 3 amendments — 2026-12-11 (launch reality, TID rename, measured ladder)

Appended by the Shift 3 coordinator; sections above are NOT rewritten — this
subsection corrects the record where Shift 3's source research proved it
wrong, and the corrections govern from here.

- **(a) The launch assumption in §0.3/§0.4/§3.1 is WRONG.** Luma does not
  scan-and-launch `/luma/sysmodules/`. PM launches sysmodules only via NS's
  stock dependency list; an SD CXI only *substitutes* for a stock TID under
  an exact `<16-hex TID>.cxi` filename (lanes/s3-launch/LAUNCH.md, Luma
  pinned 78d2a27c). Packages #3/#4 as packaged can never execute and are
  DO-NOT-RUN. The launch-vehicle question is Nate's decision
  (lanes/s3-fallback/DECISION-MEMO.md §9: Option A = nfc substitution,
  Option B = direct LaunchTitle after one tap per boot). Nothing is built
  toward either option without his word.
- **(b) Program ID renamed: `00040130000caa01` → `00040130000caa02`** for
  any future novel-TID build. Direct `pm:app` LaunchTitle of a `00040130`
  TID ending in `01` panics PM (LAUNCH.md); the `…caa01` ID is retired as a
  landmine. (Under Option A the module carries nfc's TID instead; the
  rename governs the Option B / standalone shape.)
- **(c) The capture-path map replaces §5.1's single guess.**
  lanes/s3-rosalina/ROSALINA.md + lanes/s3-ntr/NTR.md +
  lanes/s3-grants/GRANTS.md: the proven mechanisms are grant-free (Luma
  bit-31 window dereference; RSF static VRAM mapping, kernel-enforced
  read-only; ImportDisplayCaptureInfo without the GPU right). The
  path-battery probe (lanes/s3-probe2/, AUDIT-4 signed CLEAN-WITH-NOTES)
  tests every path in one session from a .3dsx vehicle (Test Package #5).
- **(d) §10's R0 target is ASPIRATIONAL on measured numbers**
  (lanes/s3-qemu/QEMU-MEASURE.md): top-screen q70 4:2:0 encode ≈ 20 ms at
  804 MHz (instruction-counted under qemu, CPI-central) — R5-class service
  is the honest in-budget expectation at the current encoder; 268 MHz
  sustains no rung (New-3DS-only is arithmetic). Encoder optimization
  (lanes/s3-encopt/) may revise this; Spike #2's hardware log remains the
  calibration that settles it.

---

## 11. THE DECISION — Option B (Nate, 2026-12-11, 23:30 EST)

Appended the night the decision was made. This section governs the launch
vehicle from here; where it conflicts with §0.3/§0.4/§3.1's original
boot-autostart framing, this section wins (the §9.9 corrections already
voided that framing's mechanism; this section replaces its product shape).

### 11.1 What was decided, and the record of the alternative

Nate was offered the two honest vehicles from
`lanes/s3-fallback/DECISION-MEMO.md` §9, with the crew's recommendation
for A stated openly:

- **Option A — nfc substitution.** Our program on the SD card under the
  stock NFC (amiibo) sysmodule's identity, started by the system at
  boot. Full autostart; amiibo dead while installed. **DECLINED by
  Nate**, despite the recommendation.
- **Option B — one tap per boot, nothing replaced.** **CHOSEN by Nate.**

His reasoning, as stated: **nothing replaced, period.** The streamer
keeps its own identity; nothing stock is replaced, shadowed, or
patched. Recorded plainly: the §0.2 no-replacement rule was NOT amended
to accommodate Option A. It stands **exactly as written, unamended** —
§0.2 item 3 continues to reject replacing or patching stock sysmodules
in any form, SD-side substitution included. No future lane is to
re-propose Option A, nfc substitution, or any other stock-TID shadow
without Nate explicitly reopening this section.

### 11.2 Promise-list amendment (permanent)

- **REMOVED, permanently:** "capture starts by itself at power-on."
  This comes off the product's promise list and does not come back
  under Option B. (§10's setup-friction axis is scored accordingly:
  boot → one launcher tap → picture.)
- **KEPT, unchanged:** after the single launcher tap, the capture
  program runs for the **whole session** — HOME menu, every title,
  game switches, both screens — with no further taps. Removal is still
  deleting files from the SD card. Nothing is ever written to the
  console itself. §0 is untouched in every other particular.

### 11.3 The chosen architecture (Option B vehicle)

Two SD-card artifacts, both ours, both under our own identities:

1. **The capture program** — the streaming module, program ID
   **`00040130000caa02`** (UniqueId `0xCAA`; the `…caa01` ID is retired
   as a PM-panic landmine, §9.9(b)), placed on the SD card at
   **`/luma/sysmodules/00040130000CAA02.cxi`** — the filename the
   loader constructs from *our own* TID. No stock TID is named,
   shadowed, or involved: the loader's by-TID CXI service is used for a
   title ID that is ours alone and exists nowhere on NAND.
2. **The launcher** — a zero-install homebrew app
   (`/3ds/3dscapture-launcher/3dscapture-launcher.3dsx`, run from the
   Homebrew Launcher; nothing is installed). Once per boot the user
   opens it and taps **Start capture**. It issues `pm:app`
   `LaunchTitle` for our TID (flags 0, media type NAND — the value PM
   itself uses for sysmodule launches; the loader's CXI branch does not
   consult media type) and exits. A second tap is a harmless no-op:
   PM's LaunchTitle returns success with the existing process if the
   TID is already running. The launcher also offers **Stop capture**
   (`pm:app` `TerminateTitle`), so a session can end without a reboot.

**Why it persists (source-proven, pinned Luma `78d2a27c`; full proof in
`lanes/s4-b-mechanism/MECHANISM.md`):** PM sets `PROCESSFLAG_AUTOLOADED`
only on dependency-launched processes, and its unused-dependency
cleanup only ever terminates AUTOLOADED processes. A directly
LaunchTitle'd process is nobody's dependency, so nothing in PM's
lifetime machinery touches it — not the launcher's exit, not HOME, not
an application's launch or termination. It ends only on an explicit
TerminateTitle, a reboot/firmlaunch, or its own exit. The loader serves
our CXI for our TID with no NAND title presence required
(`RegisterProgram` tries the SD CXI before any NAND fallback for every
`0x00040130` TID), and reads the program's exheader from our file.

**Requirements this vehicle adds (test cards must state them):** Luma's
"Enable loading external FIRMs and modules" ON (the loader's CXI branch
checks it), Luma booting in SD mode, Luma ≥13.0 for the CXI form.

### 11.4 §0.4 file list — amended for the Option B shape

The §0.4 table's row 1 (friendly filename `3dscapture.cxi`, TID
`…caa01`, "loaded at boot because it sits in the folder Luma scans") is
**superseded** for the shipping shape by:

| # | Path on SD card | What it is / what it does |
|---|---|---|
| 1 | `/luma/sysmodules/00040130000CAA02.cxi` | The capture program (streaming module), program ID `00040130000caa02`, our own identity. Inert on the card until the launcher asks PM to launch that TID; the loader then serves this file. Never launched at boot; nothing stock shares or loses its identity to it. |
| 2 | `/3ds/3dscapture-launcher/3dscapture-launcher.3dsx` | The launcher app. Run manually once per boot from the Homebrew Launcher; issues the LaunchTitle (and optionally TerminateTitle) and exits. Not installed; lives in the ordinary homebrew folder. Its own log (`launcher.log`, same folder) is created at runtime on SD only. |
| 3 | `/3ds-capture/config.txt` | Unchanged from §0.4 row 2. |
| 4 | `/3ds-capture/capture.log` | Unchanged from §0.4 row 3 (runtime-created, SD only). |

Removal (§0.5) is unchanged in substance: delete rows 1–2 and the
`/3ds-capture/` folder, reboot — the console is completely stock; with
the files gone there is not even a launchable TID left. The probe
packages keep their own file lists as recorded in their cards;
**Packages #3/#4 remain DO-NOT-RUN** (their `…caa01` CXI can never
execute), and **Test Package #5 is unchanged by this decision** — the
capture-path battery runs in a normal app under any vehicle.

### 11.5 What this decision does NOT change

- §0 entire, including the rejected-by-name list (§0.2) and the
  dev-unit-only test rule (§0.6, §6.3 graduation gate).
- The capture-path work: Package #5's battery decides the capture
  mechanism independently of the vehicle; the chosen path drops into
  this module behind its capture interface when the verdict lands.
- The WCF2 protocol, the ladder, the budgets (§4.1), and the §10
  matrix — except the setup-friction scoring noted in §11.2.
