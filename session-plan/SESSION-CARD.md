# SESSION CARD — 3DS CAPTURE: ONE SITTING, THREE PACKAGES (#5 → #6 → #2)

**DEV UNIT ONLY — the Mario-edition dev unit. Do NOT put any of this on the red launch-day New 3DS XL — it is excluded from this session, by name.**
The red XL only ever gets proven things. Everything below is an experiment on the dev unit.

This is an umbrella card. It takes you through three test packages in one sitting, in this order, because each one answers a different, independent question:

1. **Stage 1 — Package #5 (probe2 path battery):** which capture paths work at all on this console?
2. **Stage 2 — Package #6 (Option B vehicle):** does the one-tap-per-boot launch vehicle launch, stay resident, stream, and stop?
3. **Stage 3 — Package #2 (Spike #2 FULL):** how fast is the on-console JPEG encoder, really? (This is the encoder-calibration run.)

The detail for each stage lives on its own card — `test-package-5/TEST-CARD-05.md`, `test-package-6/TEST-CARD-06.md`, `test-package-2/TEST-CARD-02.md`. This card covers everything *between* the stages: what to stage when, what to pull off the card when, and what each result means. **Follow this card for the order and the transitions; follow the per-package card inside each stage.**

Safety, in the project's own §0 language: everything in this session is **SD-card only**. Nothing is installed, nothing is written to the console itself, no CIA, no NAND, no FIRM, nothing stock is replaced, shadowed, or patched. Deleting the files on the combined removal list at the end of this card, plus a reboot, removes everything — nothing else exists.

---

## ⚠️ The one rule that makes this session work: extract ONE package at a time

Packages #5 and #6 **both** place a file at `/3ds-capture/config.txt`, and the two copies are **different**:

- #5's config is the battery config — the module defaults **plus one extra line, `probe_paths=all`**. Without that line, the Stage 1 battery does not run all its steps.
- #6's config is the module's plain default config — **no probe keys**.

All three packages also place `PLACEMENT.txt` and `REMOVAL.txt` at the card root, and each package's copies overwrite the previous package's.

So: **do not extract all three zips up front.** If you did, whichever config was extracted last would silently be the config *every* stage runs on — Stage 1 could run without `probe_paths=all`, or Stage 2 could run on the probe config. Instead, this card has you extract each package **at the start of its own stage**, while the card is already in the PC to collect the previous stage's log. One extraction per stage, in order. That is the whole trick, and it is why the stages below are written the way they are.

The logs, by contrast, never collide — each stage writes its own file at its own path, and no stage overwrites or deletes another stage's log:

| Stage | Log file on the SD card |
|---|---|
| 1 (#5) | `/3ds-capture/app-probe.log` |
| 2 (#6) | `/3ds-capture/capture.log` **and** `/3ds/3dscapture-launcher/launcher.log` |
| 3 (#2) | `/3ds/witnesscast-spike2-full/spike2.log` |

Pulling each log right after its stage (this card's flow) is still the right move: it is a backup if anything later goes wrong, and it keeps each stage's evidence separate and labelled.

---

## Session-start checklist — do all of this ONCE, before Stage 1

### On the PC

1. Have all three zips ready in one place: `test-package-5-sd.zip`, `test-package-6-sd.zip`, `test-package-2-sd.zip`. In the project tree each one lives in its own folder — `test-package-5/test-package-5-sd.zip`, `test-package-6/test-package-6-sd.zip`, `test-package-2/test-package-2-sd.zip` — copy all three into one folder on the PC first. **Do not extract any of them yet** (see the rule above).
2. **Wi-Fi:** put the PC and the dev unit on the **same Wi-Fi network**. Stages 2 and 3 both need it; Stage 1 does not, but there is no reason to switch networks mid-session.
3. **Viewer ready:** have the PC viewer ready to open — the standalone WCF2 viewer used for the earlier spike packages. It is the file `spike2-full/pc_viewer.py` in the project tree (an identical copy sits at `test-package-2/pc/pc_viewer.py`); you open it with `python3 pc_viewer.py <console-ip>` — it connects to the console, which is the side that listens on data port **39733** and answers discovery on **39734**. You will need the dev unit's IP address for that command: the easy place to get it is your router's connected-devices list (the console does not show it on its HOME menu). Package #6 ships no viewer of its own; it streams to this one. What you will see in Stage 2 is the module's **synthetic test pattern** (colour bars, sweeping bar, bouncing box, counter) — not your real screens. That is deliberate.
4. **Spike #2 viewer ready:** keep Package #2's own viewer handy at `test-package-2/pc/pc_viewer.py` (on the PC — it never goes on the SD card). It needs **Python 3 with Pillow**. Stage 3 uses this exact file: `python3 pc_viewer.py <console-ip>`, or `python3 pc_viewer.py --probe <console-ip>` for the discovery check.
5. Make a folder on the PC for this session's logs (e.g. a `session-logs/` folder next to the three zips) — each stage's log(s) get copied into it as you go, so nothing depends on the card surviving to the end.

### On the SD card (card in the PC, before Stage 1's extraction)

6. **Clean the sysmodules folder — once, now:** look in `/luma/sysmodules/` on the card (if the folder isn't there, there is nothing to clean — skip ahead). If it still holds a leftover **`3dscapture.cxi`** or **`00040130000CAA01.cxi`** (from Packages #3/#4), **delete it**. Packages #3/#4 are DO-NOT-RUN and stay that way; this just keeps the folder clean so only one capture module is ever present. (This is Package #6's pre-step, done once here at session start instead of mid-session.)

### On the dev unit

7. **Luma check — once, now:** hold **SELECT** at boot to open the Luma config and confirm:
   - Luma **≥ 13.0**, booting **from the SD card**.
   - **"Enable loading external FIRMs and modules" — ON.** This is the one setting Package #6 needs.
   - **"Enable game patching" does not need to change** — leave it wherever it already is.
   
   Package #5 and Package #2 need no settings change at all; this one check covers the whole session.
8. Confirm you are on the **Mario-edition dev unit**. Not the red XL. (Yes, again — by name.)

---

## STAGE 1 — Package #5: the capture-path battery

*Full detail: `test-package-5/TEST-CARD-05.md`, steps 6–15. This stage answers: which capture paths work on this console?*

1. Card in the PC: extract **`test-package-5-sd.zip`** to the **root of the SD card**. It places exactly:
   - `/3ds/probe2/probe2.3dsx`
   - `/3ds-capture/config.txt` — the battery config, with `probe_paths=all`
   - plus `PLACEMENT.txt` and `REMOVAL.txt` at the card root.
2. Card back in the dev unit, boot normally, open the **Homebrew Launcher**, run **probe2**.
3. **What you'll see:** almost nothing — the probe has no screen of its own and the display may sit dark; that is expected. Give it **at least 2 full minutes** (one step waits about a minute on purpose). **Do not power off.** It is done when the app exits on its own and you are back at the Homebrew Launcher list.
4. No sound arrangement is needed — the battery's DSP step (V7) is opportunistic evidence only in this app, not the audio verdict.
5. **If the app errors out or drops back early:** the log is written line by line as it goes, so it still names the last attempt it made. Send it anyway, exactly as it is.
6. **If the console reboots right at the very end:** that is the last step (V9, the kernel backdoor copy) — a known risk point, and everything before it is already saved in the log. **This does not end the session.** Let it reboot, and continue to the Stage 1 send-back below, then Stage 2. That ending is itself an answer.

### Stage 1 send-back

7. Power off, card in the PC, copy **`/3ds-capture/app-probe.log`** into your session folder (label it Stage 1). Send the whole file, unedited. (This package never creates a `capture.log` — `app-probe.log` is the only log it makes.)
8. **Leave everything else from Package #5 on the card for now.** Do not delete its `config.txt` by hand — Stage 2's extraction replaces it with the correct config, in the right order, in the next step. The combined removal at the end of this card cleans up all three packages at once.

---

## STAGE 2 — Package #6: the Option B vehicle (one tap per boot)

*Full detail: `test-package-6/TEST-CARD-06.md`, steps 7–19. Its step 5 (Luma check) and step 6 (sysmodules clean-up) are already done — you did them once in the session-start checklist above. This stage answers: does the launch vehicle work end to end — launch, residency, streaming, stop, reboot behaviour? It streams a synthetic pattern only; real screen capture is Stage 1's question.*

1. Card still in the PC from the Stage 1 send-back: extract **`test-package-6-sd.zip`** to the **root of the SD card**. It places exactly:
   - `/luma/sysmodules/00040130000CAA02.cxi` — the capture module, under its own title ID
   - `/3ds/3dscapture-launcher/3dscapture-launcher.3dsx` — the launcher app
   - `/3ds-capture/config.txt` — the module's default config, **overwriting Stage 1's battery config. This overwrite is intended and is the reason for the one-package-at-a-time rule.** Stage 1 is finished and its log is already copied off, so nothing is lost.
   - plus `PLACEMENT.txt` and `REMOVAL.txt` at the card root (overwriting Stage 1's copies — also intended; the combined removal list at the end of this card is the one to use).
   
   Stage 1's `app-probe.log` sits in the same `/3ds-capture/` folder and is **not** touched by this extraction.
2. Card back in the dev unit, boot normally, **PC viewer ready and open**.
3. **Confirm NO stream before the tap.** Boot to the HOME menu and check the viewer: nothing should be streaming. That silence is the Option B promise — the module does not start by itself at power-on, ever.
4. Open the **Homebrew Launcher**, run **3dscapture-launcher**, press **A** (Start capture). Success reads "capture started (capture was already running or started - PM success covers both)". Press **START** to exit the launcher.
5. **Check the PC viewer:** open it with `python3 pc_viewer.py <console-ip>` (the viewer from session-start step 3; the dev unit's IP is in your router's connected-devices list). The synthetic test pattern should now be streaming (colour bars, sweeping white bar, bouncing orange box). The module also answers discovery probes like the earlier spikes, but this viewer's probe still needs the IP first — the router list is the way in.
6. **Residency check:** launch any game, play for a minute, press **HOME**, return to the menu. The stream should **still be alive** on the viewer.
7. **No-op check:** reopen the launcher, press **A** again — harmless no-op, same success wording, stream uninterrupted.
8. **Stop check:** in the launcher, press **X** (Stop capture), then **START** to exit. The stream should end. **Do not skip this step** — Stage 3 uses the same network port (39733), so the module must be stopped before Stage 3 starts.
9. **Reboot check:** reboot the console. Confirm again that **no stream appears** until the launcher is opened and A is tapped — one tap per boot, every boot. (After this reboot the module is not running, which also leaves the port free for Stage 3.)
10. **If anything fails at any step** — a FAILED Result code in the launcher, no stream, a stream that dies early: note which step, and send the logs anyway. The logs are written as things happen, so even a failed run says where it stopped.

### Stage 2 send-back

11. Power off, card in the PC, copy **both** logs into your session folder (label them Stage 2), whole and unedited:
    - `/3ds-capture/capture.log` — what the module said about itself (boot block, `NET state=LISTENING`, `SELFTEST` line, `STATS` lines while you were connected).
    - `/3ds/3dscapture-launcher/launcher.log` — what the launcher did, with every Result code.
12. **If `/3ds-capture/capture.log` is not there at all:** that is itself the result — it means the module never ran, so the failure is at the launch/loader step, and `launcher.log` (next section's branch table) is the log that names where. Send `launcher.log` and say plainly that `capture.log` was absent.
13. Leave Package #6's files on the card for now — **except:** do not open the launcher again during Stage 3. The module stays inert unless tapped, and Stage 3 needs the port to itself.

---

## STAGE 3 — Package #2: Spike #2 FULL (both screens, JPEG, encoder calibration)

*Full detail: `test-package-2/TEST-CARD-02.md`. This stage answers: what does the on-console JPEG encoder actually cost on real hardware? Its log feeds the encoder calibration (`calibrate.py`) that prices the streaming ladder. Note: this package was re-staged on 2026-12-11 with a logging-precision fix — the FRAME log lines now carry raw `enc_ticks` alongside `enc_ms`, which is exactly what the calibration needs. Steps on its card are unchanged.*

1. Card still in the PC from the Stage 2 send-back: extract **`test-package-2-sd.zip`** to the **root of the SD card**. It creates exactly one folder:
   - `/3ds/witnesscast-spike2-full/` (containing `witnesscast-spike2-full.3dsx`)
   - plus `PLACEMENT.txt` and `REMOVAL.txt` at the card root (overwriting Stage 2's copies — intended; use the combined removal list at the end of this card).
   
   This package places **no** `config.txt`, so there is no config interaction with Stages 1–2 in either direction.
2. Card back in the dev unit, boot normally. Dev unit and PC on the **same Wi-Fi** (already set up at session start).
3. Open the **Homebrew Launcher**, launch **witnesscast-spike2-full**.
   - Top screen: its own test pattern (colour bars).
   - Bottom screen: a different test pattern (stripes with a yellow border) — deliberately different, so a flipped or swapped screen is obvious.
4. On the PC, from Package #2's `pc/` folder:
   - Discovery check (optional): `python3 pc_viewer.py --probe <console-ip>` — in this build `--probe` takes the console IP (a unicast probe) and should print the console's stream port and protocol version 2. A bare `--probe` with no IP does not search the network in this build. **If `--probe` prints "not found", that is not a stop:** run the viewer command below anyway — it falls back to the standard port and connects directly.
   - The console's IP: get it from your router's connected-devices list while the app runs. (It is also written in the app's log, `/3ds/witnesscast-spike2-full/spike2.log`, on the card — but that only helps after a run, since the card is inside the console while the app is running.)
   - Run: `python3 pc_viewer.py <console-ip>` — a window should open showing **both screens stacked, live, as JPEG pictures**. The window title updates about once a second with per-screen fps (top and bottom separately), a corrupt-frame count, and frame counters. Targets are top 20 fps / bottom 5 fps at JPEG quality 70 — whatever the hardware actually achieves is part of what this test measures, so whatever you see is the answer, not a failure.
5. Press **START** on the console to quit the app cleanly. (A clean exit matters: the log's CLEAN EXIT totals are one of the calibration's cross-checks.)

### Stage 3 send-back

6. Power off, card in the PC, copy **`/3ds/witnesscast-spike2-full/spike2.log`** into your session folder (label it Stage 3), whole and unedited.
7. Also send **one line on what you saw**: both pictures yes/no, and roughly what fps the viewer title showed for top and bottom.

---

## BRANCH TABLE — what each log can show, and what each outcome triggers

**Read this first, because it decides how you feel about a bad Stage 1:** the three stages answer **independent** questions. A negative result in one stage is a result, not a stopped session. In particular: **even if Stage 1's log comes back all-DENIED, the session still continues to Stages 2 and 3** — the Option B vehicle question (Stage 2) and the encoder-cost question (Stage 3) do not depend on any capture path working. Do not stop the sitting for a verdict; stop only for a console that won't boot or won't run the next app, and even then, send whatever logs exist.

### `app-probe.log` (Stage 1, Package #5) — parsed by `parse_capture_log.py` (probe-2 per-path triage)

The payoff is one `PATH` line per capture path (`WORKS` / `DENIED` / `FAULTED` / `SKIPPED`), plus the DSP verdict, then the `PROBE VERDICT` / `SELFTEST` lines.

| What the log shows | What it means | What it triggers |
|---|---|---|
| At least one pixel path `WORKS` (`bit31-pixels`, `static-window`, or `gx-transfer`) | A capture mechanism is proven **in the app vehicle** (widest grants). Combined readings name the shape: bit31-pixels WORKS + static DENIED/SKIPPED = the bit-31 window is the path; static-only = the static VRAM window is the path; gx-transfer WORKS with no direct-read path WORKS = GX-only, the transfer-based (O3) design is the only proven shape. | That mechanism becomes the design path, **subject to the same result in the CXI (sysmodule) vehicle** before the module design relies on it — app verdicts are not sysmodule verdicts. Backdoor WORKS alongside bit31-pixels only corroborates the window read; the backdoor is a cross-check, never the plan. Session continues to Stages 2–3 regardless. |
| **Every path DENIED / SKIPPED / FAULTED — no path WORKS (complete log)** | **Capture verdict negative:** no capture path works in the vehicle with the widest grants; a sysmodule result can only be narrower. | **Phase 1 stops on this evidence** unless desk work finds a new path (per-path next steps in the triage addendum: e.g. register-offset desk-check for a bit31-regs DENIED — no memory scanning; a source-VA desk fix for a gx-transfer FAULTED/`queue-timeout` — GX unproven, not disproven). **The session still continues to Stages 2–3** — vehicle and encoder questions are independent of this verdict. |
| Log **truncated** — no `PATH` lines, no `PROBE VERDICT` (includes the console rebooting at the very end) | The battery never finished; PATH lines are only written at the end. The last `try=` line names the step that was running; a log ending at the V9 POINT OF NO RETURN line reads as backdoor = FAULTED, every other path NOT-REPORTED (not denied — unreported). Base branch: O8. | Everything in the log before the truncation still stands as evidence. A revised probe **skipping** the faulting step may be proposed — the same battery is **never re-run unchanged**. Session continues (after the reboot, if there was one) to Stages 2–3. |
| Log **absent entirely** | The app died at or before SD bring-up — no evidence was ever written. | Report exactly that ("no `app-probe.log` was created"). Not a capture verdict. Session continues to Stages 2–3. |
| DSP line (`dsp` path, from the DSP VERDICT) — any result | **Opportunistic evidence in the app vehicle only.** Even a WORKS (`C1-PASS-CANDIDATE`) is **not** the audio verdict and does not retire the sysmodule audio question (C1). | Nothing escalates from this line alone. Phase 4 audio keeps its own gates and its own session. |
| Individual path notes | bit31-regs DENIED with pixel steps SKIPPED = expected knock-on (they were gated on it), not three separate failures. static-window SKIPPED with reason `census-not-mapped` in the app says nothing about the mapping CXI — the RSF question stays open for the CXI session. gx-transfer SKIPPED with `right-unavailable` is a timing result, not a denial. | Read with the parser's per-path triage, not by hand-upgrading evidence lines into verdicts. |

### `launcher.log` + `capture.log` (Stage 2, Package #6) — `capture.log` parsed by `parse_capture_log.py`

| What the logs show | What it means | What it triggers |
|---|---|---|
| `launcher.log`: Start action `result=0x00000000 OK`; `capture.log` present with boot block, `SELFTEST result=DEGRADED reason=synthetic-capture`, `NET state=LISTENING`, `CLIENT_CONNECTED`, and `STATS` lines while connected | **The vehicle works:** the launcher launched our module under its own TID, it came up, listened, streamed. (`DEGRADED reason=synthetic-capture` is the *expected* self-test result for this package — the module streams a synthetic pattern by design.) | Vehicle proven for launch/stream. The remaining card checks (residency, no-op, stop, reboot) complete the verdict. Real capture drops into this vehicle once Stage 1's mechanism is chosen and proven in the CXI vehicle. |
| `capture.log` **absent**, `launcher.log` shows a Start `FAILED` Result code | **Vehicle failed at the loader step:** PM/the loader never ran the module, so it never got to write its log. The Result code in `launcher.log` names where it stopped (init vs. LaunchTitle). | Desk diagnosis against that Result code and the session-start checks (Luma ≥13.0 from SD, "Enable loading external FIRMs and modules" ON, no leftover caa01 CXI). Do not re-run blind. Stage 3 still runs — it is a plain homebrew app and does not use this vehicle. |
| `capture.log` **absent**, `launcher.log` shows Start `OK` | The launch call succeeded but the module produced no log — it died before/at its own SD log bring-up, or never actually started despite the success code. | Report exactly that shape (Start OK + no `capture.log`); it separates "loader refused" from "module died early" for the desk work. Stage 3 still runs. |
| `capture.log` shows `SELFTEST result=INERT` (reasons include `srv-denied`, `thread-create`, `socket`, `bind-listen`) | The module launched but parked itself inert — a service, thread, or network step was denied/failed. The `reason=` token names which. | That reason is the desk task. The vehicle (launch) half is proven; the module half is not. Session continues to Stage 3. |
| Stream works but **dies on game launch / HOME trip**, or the **no-op A press kills it**, or **X does not stop it**, or a **stream appears after reboot with no tap** | A specific residency/lifetime promise failed (or, for the last one, the Option B "never starts by itself" promise failed). `capture.log`'s NET/STATS lines, lined up against which step you were on, show where it ended. | Note **which step** — that note plus the logs is the evidence. Each failure is its own desk task; none of them blocks Stage 3 (after a reboot, which the reboot check does anyway). |
| `STATS` windows with derived `cpu_frac` over **0.25** | The module's synthetic streaming cost exceeded the DESIGN §10.3(8) budget in that 5-second window (the parser derives `cpu_frac` from `busy_ms`/window and flags it; the check is per-5s-window, coarser than the design's any-1-second rule). | A budget finding against the module build, reported with the log — not a session failure. |

### `spike2.log` (Stage 3, Package #2) — consumed by `calibrate.py` (Shift 4 polish lane)

| What the log shows | What it means | What it triggers |
|---|---|---|
| Complete log: `BOOT` (with `crc32_test` matching), FRAME lines for both screens carrying **`enc_ticks`**, TICK lines with per-screen fps, and a `CLEAN EXIT` line | The full calibration input. `calibrate.py` prefers `enc_ticks` (sub-millisecond) over `enc_ms`, computes per-screen encode-time distributions and achieved fps, derives the hardware factor / implied CPI against the host + QEMU models, and re-prices every ladder rung. | **Encoder calibration:** the calibrated ladder table — which rungs are SUSTAINABLE / MARGINAL / IMPOSSIBLE on real hardware — replaces the QEMU-model estimates in the streaming design. |
| FRAME lines present but **`enc_ticks` absent** (integer `enc_ms` only) | Degraded precision (±1 ms quantisation, ±4–12% at expected encode times) — should not happen with the re-staged build; if it does, the wrong (pre-re-stage) `.3dsx` was on the card. | Calibration still runs on `enc_ms` and reports the degradation in its "Missing / degraded inputs" section. Flag which build ran. |
| One screen's FRAME lines missing, or no TICK lines, or no `CLEAN EXIT` | Partial data: per-screen calibration impossible for the missing screen; achieved-fps and totals cross-checks unavailable. `calibrate.py` reports each absence instead of crashing. | A degraded calibration for the screen(s) that did report; the missing piece is named, not guessed. A missing CLEAN EXIT usually just means the app wasn't quit via START. |
| No usable FRAME or TICK data at all | Nothing to calibrate (exit code 2 from `calibrate.py`). | Report the log as-is plus your one line on what you saw on the viewer — the viewer's fps title is then the only encoder evidence from this stage. |
| Viewer showed both pictures but fps well under the 20/5 targets | That **is** the measurement — the spike has no governor, so its fps is the honest hardware number at quality 70. | Feeds the same calibration; low numbers re-price the ladder downward, they do not fail the session. |

---

## Final send-back checklist — ONE combined list

Send all of these, whole and unedited, each labelled with its stage:

- [ ] **Stage 1 (#5):** `/3ds-capture/app-probe.log`
- [ ] **Stage 2 (#6):** `/3ds-capture/capture.log`
- [ ] **Stage 2 (#6):** `/3ds/3dscapture-launcher/launcher.log`
- [ ] **Stage 3 (#2):** `/3ds/witnesscast-spike2-full/spike2.log`
- [ ] **Stage 3 (#2):** one line on what you saw — both pictures yes/no, roughly the viewer's top/bottom fps.
- [ ] Any **step notes** for failures: which stage, which step, what the console/viewer did. (Especially: Stage 1 end-of-run reboot yes/no; Stage 2 which check failed, if any.)
- [ ] If any log above is **missing**, say so by name instead of skipping it — a missing log is a result (see the branch table).

(If you followed the stages above, you already copied each log off right after its stage — this list is the check that all four files actually got sent.)

---

## Combined removal list — all three packages, complete

Do this once, at the end of the session (or whenever you want the card clean). Power off, mount the SD card on a PC, and delete:

**Package #5 files:**
- `/3ds/probe2/probe2.3dsx` (and the now-empty `/3ds/probe2/` folder)
- `/3ds-capture/app-probe.log` (runtime-created)

**Package #6 files:**
- `/luma/sysmodules/00040130000CAA02.cxi`
- `/3ds/3dscapture-launcher/3dscapture-launcher.3dsx`
- `/3ds/3dscapture-launcher/launcher.log` (runtime-created)
- `/3ds/3dscapture-launcher/` — the now-empty folder itself

**Package #2 files:**
- `/3ds/witnesscast-spike2-full/` — the whole folder (the `.3dsx` **and** its runtime-created `spike2.log`)

**Shared files (placed by all three packages; delete once):**
- `/3ds-capture/config.txt`
- `/3ds-capture/capture.log` (runtime-created by #6's module; listed here once — it lives in the shared folder)
- The rest of the `/3ds-capture/` folder, once the files above are gone
- `/PLACEMENT.txt` and `/REMOVAL.txt` at the card root (the copies on the card are whichever package was extracted last — Stage 3's — which is why this combined list, not the on-card `REMOVAL.txt`, is the complete one)

Then reboot. Nothing remains anywhere — nothing else was placed by any of the three packages, nothing was ever installed, and nothing was ever written outside the SD card. With the files gone there is not even a launchable title ID left, and the console boots completely stock. Booting with the SD card out removes everything from the boot just as completely.

---

# APPENDIX (added 2026-12-12, Shift 5 closeout) — After the session: what the viewer does when things go wrong

*This appendix does not change any step above. It is lifted in plain
words from the RECOVERY BEHAVIOUR section of
`lanes/s5-disc-inject/DISC-INJECT.md` (failure-injection suite:
11/11 PASS, PC-side against simulator consoles killed/frozen with real
signals; loopback timings flatter absolutes — the behaviour and bounds
are what transfer to a real LAN).*

- **The console dies or is unplugged mid-stream (connection drops):**
  the picture stops being presented as live almost immediately. The
  viewer quietly tries to reconnect on its own — first the address
  it remembers, then by sweeping the network — with a handful of
  tries spread over a few seconds. If the console comes back (even at
  a **new address**, e.g. after a router reboot reshuffles IPs), the
  stream just resumes by itself and the viewer remembers the new
  address for next time. Nate does nothing.
- **The console freezes but the connection stays open** (the sneaky
  case — no disconnect, just no more pictures): after **5 seconds**
  of no new frames the viewer stops pretending and shows the
  **"picture has gone dark"** state, with plain words saying the
  stream stopped and listing the likely reasons (console asleep, DS
  mode, stream ended, connection lost). It never leaves a stale
  frozen frame on screen labelled as live.
- **The console never comes back:** the viewer tries a bounded
  number of times and then **stops on its own** — no infinite
  retrying, no spinning. It lands on the manual screen ("the
  connection was lost and automatic reconnect has stopped… find your
  console, or type its IP address"), and typing the address always
  works. That's the floor, and it's never removed.
- **Something else is sitting at the console's old address** (a
  laptop, a printer, anything that merely answers on the port): the
  viewer **refuses to call it the console**. It is never connected to
  as the stream, never remembered as the console's address, and the
  viewer keeps looking for the real console elsewhere. An address is
  only ever remembered after the device there proves itself — a
  proper discovery reply or a real, checksum-valid video frame.
- **Two consoles on the network, one chosen:** the viewer sticks to
  the chosen one through drops and reconnects. It will exhaust its
  retries rather than silently switching to the other console, and
  it doesn't even knock on the other console's stream port while
  looking.
- **The viewer is restarted mid-session:** it reconnects to the same
  console straight from the remembered address, fast, with the same
  proof check as always — a remembered address alone is never enough.
- **A different console takes the old console's address:** the viewer
  will treat it as the same console and keep streaming (the protocol
  carries no serial number to tell consoles apart; on a home network
  this is by design).

## Tool to run on the four returned logs

When the session's four logs come back (`app-probe.log`,
`capture.log`, `launcher.log`, `spike2.log`), run the combined triage
runner — `lanes/s5-triage/session_triage.py` (selftest 40/40 PASS):

```sh
python3 lanes/s5-triage/session_triage.py \
  --app-probe app-probe.log \
  --capture capture.log \
  --launcher launcher.log \
  --spike2 spike2.log \
  [--route {bgr8,rgb565}] [--out sheet.txt] [--markdown sheet.md]
```

It emits one combined verdict sheet for the whole session
(Package #5 capture verdict + Package #6 vehicle verdict + Package #2
calibration input), instead of three separate per-package readings.
