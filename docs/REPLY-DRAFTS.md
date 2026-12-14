# REPLY DRAFTS — 3DS Capture session (#5 → #6 → #2)

**RECORD ONLY — drafted 2026-12-13, Shift 7, Lane C. NONE of these have been sent, and none are to be sent from this file. When a log lands, the parent picks the matching draft, fills the `<…>` slots from the triage sheet, and sends it through the normal chat flow.**

How to use: one draft per main branch, in session order. Every draft says the same three things: what his log proved, what happens next, and what (if anything) he needs to do. Fill-ins are the sheet's own numbers — never estimate them.

---

## PACKAGE #5 — `app-probe.log` (Stage 1: which capture paths work)

### 5-A — WIN: bit31-pixels WORKS (direct read)

**3DS CAPTURE — Package #5 result: direct read works**

Your log proved it: the probe read live pixels straight out of the framebuffer through the bit-31 window — real checksums, nonzero picture data, and the picture changed between reads, so it's live, not a frozen copy. That's the cleanest capture mechanism on the list, and it's now proven on your dev unit.

What happens next: direct read becomes the design path for the real capture. One honest caveat — this was proven in the homebrew app, which gets the widest permissions. The same path still has to be proven inside the system module before the final design leans on it; that's a later run, not a problem with this one.

What you need to do: nothing. Keep going with the session — Package #6 is next, same sitting.

### 5-B — WIN: static-window WORKS (only)

**3DS CAPTURE — Package #5 result: the static VRAM window works**

Your log proved a capture path: the probe read live pixels through the fixed VRAM window at 0x1F000000. The direct bit-31 pixel read didn't work in the app, but this one did, so we have a proven way in.

What happens next: the static window becomes the design path. For the system-module version, there's a specific settings line (the RSF static-mapping line) that's meant to grant exactly this window — whether it works there is a question for the module's own run later. This result makes that run worth doing; it doesn't settle it.

What you need to do: nothing. Package #6 is next.

### 5-C — WIN: gx-transfer WORKS (only)

**3DS CAPTURE — Package #5 result: capture works, via GPU transfer**

Your log proved a capture path: the probe got the GPU to copy live framebuffer pixels into its own buffer, and the copy had real, changing picture data in it. Neither direct-read path worked in the app, so the transfer route is the one proven shape.

What happens next: the capture design gets built around GPU transfers into our own buffer — that's the older, well-understood design (the O3 shape), and it's now the only one with hardware proof behind it. It still needs its own proof inside the system module before the final design leans on it.

What you need to do: nothing. Package #6 is next.

### 5-D — WIN, WITH A WARNING: backdoor WORKS (only)

**3DS CAPTURE — Package #5 result: only the last-resort path worked — read this one carefully**

Your log proved exactly one path: the kernel backdoor copy (Luma's custom SVC) returned real framebuffer bytes. Every normal path — direct read, static window, GPU transfer — was denied, faulted, or skipped.

Here's the honest part: the backdoor only exists in the homebrew app. By design it can never be the mechanism inside the system module, so this result does **not** give the project a buildable capture path. It proves the framebuffer bytes are reachable on this console, which is useful evidence — but the real capture still needs a path that works in the module.

What happens next: desk work, not a build. We go through the denied/faulted evidence line by line looking for a module-viable path before anyone proposes another run to you.

What you need to do: nothing — and please still finish the session. Packages #6 and #2 answer different questions and their results stand either way.

### 5-E — ALL-DENIED (complete log, no path works)

**3DS CAPTURE — Package #5 result: no capture path works — Phase 1 stops here**

Your log is complete — the battery ran end to end — and no path worked: <per-path summary from the sheet>. That's a real answer, not a failed test. The homebrew app has the widest permissions anything on this console gets; if no path works there, a system module can only do worse, so there is nothing honest to build the capture on.

What happens next: Phase 1 stops on this evidence. The only work that continues is desk work — re-reading the denial evidence for a path nobody has thought of yet. If one turns up, it gets its own proposal and your go-ahead before anything runs again. Nobody re-runs this battery unchanged.

What you need to do: nothing about #5 — but please still run Packages #6 and #2 in this sitting. Whether the launch vehicle works and how fast the encoder is are separate questions, and those answers stay valuable whatever happens with capture.

### 5-F — NO LOG (`app-probe.log` absent)

**3DS CAPTURE — Package #5 result: no log came back**

There's no `app-probe.log` at all, which means the probe died before it could even open its log file — at or before the SD card comes up. That's the one outcome where we learn nothing about the capture paths themselves: no path was tested, so nothing is proven or disproven.

What happens next: first we check the simple things at the desk — the files landed on the card in the right places, the app was the one on the card. Depending on what that shows, a fresh run of just Package #5 may be proposed to you; it won't be assumed.

What you need to do: tell me plainly that the file wasn't there (which you've done by sending what you have), and keep going — Packages #6 and #2 don't depend on this one.

### 5-G — TRUNCATED (battery never finished / console rebooted at the end)

**3DS CAPTURE — Package #5 result: the battery stopped mid-run at <last step from the sheet>**

Your log ends in the middle of the battery, at <step>. Everything in the log before that point is real evidence and stands. The per-path verdict lines are only written at the very end, so the paths that never got their line are *unreported* — not denied, just never reached. <If it ends at the backdoor step:> The log ends exactly at the backdoor step — that's the known risky last step, and if the console rebooted there, that ending is itself the answer for that path: it faulted.

What happens next: the same battery never runs unchanged. If a follow-up is worth it, it'll be a revised probe that skips the step that stopped it, and it comes to you as a proposal first.

What you need to do: nothing. If the console rebooted, let it come back up and carry on to Package #6 — this result doesn't end the session.

### 5-H — DISCOVERY-ONLY (gsp-info WORKS, no pixel path)

**3DS CAPTURE — Package #5 result: we can find the framebuffer, but can't read it yet**

Your log proved half the problem: the graphics service handed over the framebuffer addresses with no special permission held, so *finding* the picture is solved. But every path that actually *reads* the pixels was denied, faulted, or skipped — <summary from the sheet>.

What happens next: this is a desk problem before it's another console run. We interrogate the pixel-path evidence — especially the GPU transfer's source details and the census lines — to find why the reads failed when the addresses were right. No new run gets proposed until that work says there's something new to test.

What you need to do: nothing. Package #6 is next, as planned.

*(DSP note, bolt onto any #5 draft when the sheet shows it: "One extra line in the log: the DSP audio tap read as <branch>. That's opportunistic evidence from the app only — it is not the audio verdict, and it doesn't change anything about the audio plan either way.")*

---

## PACKAGE #6 — `launcher.log` + `capture.log` (Stage 2: the Option B vehicle)

### 6-A — VEHICLE WORKS (launch + resident + stream + clean stop)

**3DS CAPTURE — Package #6 result: the vehicle works**

Your logs proved the whole Option B shape, end to end: the launcher started the module under its own title ID (Start result 0x00000000), the module booted, listened, and streamed the test pattern to the viewer (<n> stats windows, <frames_ok> frames), and Stop ended it cleanly. It stayed yours to start — one tap per boot, nothing running before the tap — which is exactly the deal you picked.

What happens next: the vehicle is proven for launching and streaming. Two honest limits: it streamed a synthetic test pattern, not your real screens — real capture is Package #5's question — and residency is proven from the module's own log lines, since the module has no heartbeat. When a capture mechanism is proven inside the module, it drops into this vehicle.

What you need to do: nothing. Package #2 is next — just don't tap the launcher again during it; the spike needs the network port to itself.

### 6-B — LAUNCH-FAILED (launcher.log shows a FAILED Result, no capture.log)

**3DS CAPTURE — Package #6 result: the launch itself failed**

The launcher's log shows the launch step failing — <PMAPP_INIT / START PMAPP_LaunchTitle> came back <result code> FAILED — and the module never wrote a `capture.log`, which fits: it never ran. So the vehicle failed at the loader step, before the module got a chance to do anything. That also means this says nothing bad about the module itself.

What happens next: desk diagnosis against that exact Result code, plus the setup checks (Luma version and boot source, "Enable loading external FIRMs and modules" on, no leftover module file from the old packages). Nobody re-runs it blind — the fix or the explanation comes first.

What you need to do: nothing. Package #2 still runs — it's a plain homebrew app and doesn't use this vehicle at all.

### 6-C — LOADER-STEP-FAILURE (Start says OK, but no capture.log)

**3DS CAPTURE — Package #6 result: launch said OK, the module never appeared**

This is the odd split outcome: the launcher's Start call returned success (0x00000000), but there is no `capture.log` — the module never ran far enough to open its own log, or never actually started despite the success code. Your log separates those two worlds ("the loader refused" vs "the module died at birth"), and we're in the second one.

What happens next: desk work on the module's first steps — its file, its placement, and its earliest boot code — since the launch call itself is off the hook.

What you need to do: nothing, beyond having sent the logs exactly as they are. Package #2 is unaffected and still runs.

### 6-D — MODULE-INERT (module booted, parked itself)

**3DS CAPTURE — Package #6 result: module launched, then parked itself inert**

The launch half of the vehicle is proven — the module started under its own title ID. But its own log ends with `SELFTEST result=INERT reason=<reason>`: a <service / thread / network> step it needs was denied or failed, so it parked itself instead of streaming. The reason word in the log names exactly which step, which is what makes this a useful failure.

What happens next: that reason is the desk task. The vehicle (getting the module running) works; the module's own setup inside it is what gets fixed.

What you need to do: nothing. Package #2 is next as planned.

### 6-E — LAUNCHED-NOT-STREAMED (listening, nobody connected)

**3DS CAPTURE — Package #6 result: module up and listening, but nothing streamed**

The module launched, booted, and reached LISTENING — then no viewer ever connected and no frames were sent. That points first at the PC side of the table (viewer, discovery, same Wi-Fi, the console's IP), not at the module and not at capture.

What happens next: we check the connection path — what the viewer did, whether discovery was answered, and the module's network lines — before anyone blames the console side.

What you need to do: nothing right now. If the desk check can't settle it, the one useful thing from your side is a note of what the viewer showed at that step — and only if you happened to notice; don't re-run anything for it.

### 6-F — STREAMED-BUT-STOP-FAILED

**3DS CAPTURE — Package #6 result: it streamed — but Stop didn't stop it**

Most of the vehicle works: it launched, stayed resident, and streamed (<frames_ok> frames). The failure is at the end: the launcher's Stop call came back <result code> FAILED, so the module wasn't terminated cleanly by the tap.

What happens next: desk-check that TerminateTitle result code. A module that can't be stopped cleanly isn't a shippable vehicle yet, even with streaming proven — this gets understood before the capture design rides on it.

What you need to do: nothing. (If the module is still running on the console, a reboot clears it — nothing about it survives a power cycle, by design.)

### 6-G — VEHICLE WORKS, STOP UNTESTED

**3DS CAPTURE — Package #6 result: vehicle works; the stop step just wasn't exercised**

Launch, residency, and streaming are all proven in the logs (<frames_ok> frames streamed). The one gap: there's no Stop line in the launcher's log, so the stop step wasn't tested in this run — either it wasn't pressed or that log didn't make it back.

What happens next: nothing new gets built on this gap; a stop check simply folds into the next run, whenever that happens for other reasons.

What you need to do: nothing — specifically, don't re-run Package #6 just for this. It'll get answered in passing next time.

### 6-H — NO LOGS / BOOT-INCOMPLETE (O8-class)

**3DS CAPTURE — Package #6 result: it stopped before it could tell us anything**

<Variant 1 — neither log exists:> Neither `capture.log` nor `launcher.log` exists, so nothing ran far enough to leave a record — the failure is at or before the SD card coming up, and there's no Result code or boot line to diagnose from.
<Variant 2 — capture.log stops after BOOT:> The module's log starts its boot block and then just stops — it never reached LISTENING and never gave a self-test verdict. It died mid-boot, and the last line in the log is where it died.

What happens next: safety first, in the project's own order — the test files come off the card using the removal list on the session card, and we confirm the console boots completely stock. The faulting step is never re-run unchanged; anything revised comes to you as a proposal first.

What you need to do: that removal + stock-boot check, when you're ready — and tell me exactly where it stopped, if the console showed anything. Package #2 is a separate app; if the console is behaving normally, it can still run.

---

## PACKAGE #2 — `spike2.log` (Stage 3: encoder calibration)

### 2-A — CALIBRATED, CENTRAL bracket (CPI ≈ 1.35)

**3DS CAPTURE — Package #2 result: encoder measured — the model was about right**

Your log is complete — both screens, per-frame timings with the fine-grained tick counts, and a clean exit — so this is the full calibration. The hardware's real cost factor came out at CPI <x.xx>, right in the central bracket the QEMU model predicted. At that measured speed, the honest rungs — the ones that genuinely hold up on hardware — are <honest rungs>; anything above them is marginal at best and won't be quoted as sustainable.

What happens next: the calibrated ladder replaces the model's guesses in the streaming design, capped at those honest rungs.

What you need to do: nothing. That's the session — thank you; the combined removal list on the session card takes everything off the card whenever you want it clean.

### 2-B — CALIBRATED, LOW bracket (CPI ≈ 1.00 — hardware faster than modelled)

**3DS CAPTURE — Package #2 result: encoder measured — better news than the model**

The full calibration ran, and the hardware came out faster than the model assumed: CPI <x.xx>, in the low bracket. That buys headroom — at the measured speed, the honest rungs are <honest rungs>, a longer list than the model would have allowed.

What happens next: the ladder gets re-priced at the measured number, and the design can plan on those rungs for real. (The number is a measurement from your log, not optimism — it comes straight from the per-frame tick counts.)

What you need to do: nothing. That's the session complete.

### 2-C — CALIBRATED, HIGH or ABOVE bracket (CPI ≈ 1.75 or worse — hardware slower than modelled)

**3DS CAPTURE — Package #2 result: encoder measured — the honest ladder is shorter**

The calibration is complete and the number is real: CPI <x.xx>, <in the high bracket / beyond the slowest bracket the model offered>. Plainly: the on-console encoder costs more than the model hoped, so fewer streaming rungs hold up. At the measured speed, the only honest rung(s) are <honest rungs> — the rest are marginal or impossible, and they won't be presented as sustainable.

What happens next: the design gets capped at what the hardware actually proved. That's the point of measuring instead of modelling — a smaller true ladder beats a bigger imaginary one, and it gets decided now rather than after building on the wrong number.

What you need to do: nothing. That's the session complete.

### 2-D — CALIBRATED-DEGRADED (CPI read, pieces missing)

**3DS CAPTURE — Package #2 result: calibration read, with gaps — <missing pieces from the sheet>**

The encode timings are in, so the headline number stands: CPI <x.xx>, bracket <bracket>, honest rungs <honest rungs>. But the log is missing <no CLEAN EXIT line / no TICK lines / the fine-grained tick counts / one screen's frames>, so <the totals cross-check / the achieved-fps check / the full precision> isn't available. <If enc_ticks absent:> One specific note: the frame lines carry only the rounded millisecond times, not the tick counts — that usually means the older build of the spike was on the card, and the calibration says so rather than hiding the rounding.

What happens next: the CPI gets used, with the gaps named wherever it's quoted. The missing pieces fold into the next spike run, whenever there is one — they don't need a run of their own.

What you need to do: nothing. That's the session complete.

### 2-E — NO LOG (`spike2.log` absent)

**3DS CAPTURE — Package #2 result: no calibration log**

No `spike2.log` came back, so Package #2 either didn't run or its log didn't get sent — either way there's no encoder measurement from this session. The streaming ladder stays exactly where it was: the QEMU model at CPI 1.35, explicitly *not* calibrated, and no rung gets quoted as hardware-honest.

What happens next: the capture and vehicle results from Packages #5 and #6 still stand and work proceeds on those — only the ladder is held. The calibration stays on the list for the next time the spike runs.

What you need to do: nothing, unless the app actually ran — in which case the file should be at `/3ds/witnesscast-spike2-full/spike2.log` on the card, and sending it whenever you next mount the card closes this out with no re-run.

### 2-F — UNCALIBRATABLE (log present, no usable data)

**3DS CAPTURE — Package #2 result: the log has nothing we can calibrate from**

The file exists, but it contains no usable frame or timing data — it reads as corrupt, cut off at the very start, or the wrong file. There's no honest way to pull a number out of it, so none will be invented.

What happens next: if the original is still on the card, a clean re-copy is all it takes — no new run needed. If the card copy is the same, then the only encoder evidence from this stage is what you saw on the viewer.

What you need to do: re-send the file whole from the card if you can; and your one line on what the viewer showed (both pictures? roughly what fps?) genuinely matters for this branch — it's the fallback measurement.

---

## COMBINED CLOSERS (bolt onto the last draft sent, once all three stages are read)

- **All three stages answered (any mix of verdicts):** "That's the full session read: capture <verdict>, vehicle <verdict>, encoder <verdict>. None of the three results cancels another — each one stands on its own log."
- **Safety branch fired anywhere (NO-LOG / TRUNCATED / BOOT-INCOMPLETE):** "The one thing ahead of everything else: files off per the combined removal list, stock boot confirmed. Nothing from this session is installed or survives that — it's SD-card files only, all the way down."

*End of drafts. Record only — not sent.*
