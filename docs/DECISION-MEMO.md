# 3DS Capture — Fallback Decision Memo: The Vehicle Problem

**Date:** 2026-12-11
**Lane:** s3-fallback (design only — nothing in this memo was built, and
nothing in it should be built until Nate decides)
**Governing facts:** `lanes/s3-launch/LAUNCH.md` (pinned Luma3DS source,
commit `78d2a27c…`), `lanes/s3-rosalina/ROSALINA.md`,
`lanes/s3-ntr/NTR.md`, `lanes/s3-grants/GRANTS.md`
**Governing constraint:** `DESIGN.md` §0, especially §0.1 (SD-card only),
§0.2 (rejected by name), §0.3 (failure-mode property), §0.4 (file list),
§0.5 (removal), §4 (the "better" checklist), §10 (competitive matrix)

---

## 0. The situation in one page

Our sysmodule **as designed cannot launch**. This is no longer a risk
or an unknown — it is a source-proven fact (LAUNCH §1, §5a):

- PM at boot launches exactly one title: NS (`0004013000008002`), whose
  TID comes from kernel config in the FIRM.
- Every other stock sysmodule starts because NS's **exheader dependency
  list** — a fixed list baked into the stock NS title on NAND — names it.
- Luma's `/luma/sysmodules/` mechanism does **not** scan that folder and
  does **not** launch anything. It only substitutes bytes: when PM is
  already launching a sysmodule TID and both Luma config flags are on
  ("Enable loading external FIRMs and modules" + "Enable game
  patching", Luma ≥13.0 for the CXI form), the loader opens
  `/luma/sysmodules/<that TID, 16 hex digits, N3DS bit cleared>.cxi`
  instead of the NAND copy.
- Our file — novel TID `00040130000caa01`, filename `3dscapture.cxi` —
  fails twice over: no stock launch ever requests that TID, and the
  filename matches no TID anyway. It would sit on the SD card inert
  forever. A hardware run of Test Package #3 as packaged would return
  **no log at all**, and that silence would prove nothing about capture.

**What is NOT in question:** the capture mechanisms themselves. On the
source evidence in ROSALINA, NTR and GRANTS, the mechanisms are
grant-free:

- Framebuffer addresses come from GPU PDC registers read through Luma's
  kernel-extension bit-31 window (`PA | 1<<31`, installed per L1 table,
  RWX-for-all, strongly ordered) — no service, no SVC, no exheader grant.
- Pixels can be read by plain CPU copy through that same window
  (NTR 3.6.1 / NTR-HR's memcpy path, proven in the `nwm` sysmodule
  process), or via Rosalina's `svcCustomBackdoor` (SVC 0x80) kernel-mode
  conversion, whose dispatch in Luma's replacement SVC handler contains
  no per-process permission check.
- The RSF static VRAM mapping (`MemoryMapping: 1f000000-1f5fffff:r`)
  is a second, self-declared route to VRAM-resident framebuffers with
  no GPU right and no GSP session (GRANTS row 3, "clean if it works").
- The GPU-right path (ReadHWRegs / GX DisplayTransfer) is the one path
  we do **not** need and should not build on: the right is single-owner
  and `AcquireRight` blocks — a background module holding it stalls the
  foreground title (GRANTS §1.4).

Those mechanisms are being proven from a `.3dsx` vehicle,
decision-free. **This memo is only about the vehicle:** what shape of
thing can be background, boot-started, and present in the HOME menu —
the three properties that make this product different from NTR — and
what each shape costs against §0 and §10.

**One-sentence summary of the pricing below:** there is exactly one
shape that delivers boot-automatic, HOME-present, system-wide capture
from SD files alone (Shape 1, substitution), and it is the one shape
that walks directly up to §0.2 item 3. Every clean shape gives up at
least one of the product's defining properties. That trade — not a
technical unknown — is what Nate is being asked to decide.

### How to read the §0 pricing

For each shape, five lines, in this order, every time:

1. **SD-only?** — does every byte it places live on the SD card?
2. **Zero NAND writes?** — at install, at runtime, and at removal?
3. **Additive-only?** — does anything stock stop running, get patched,
   or get shadowed while it is installed?
4. **Touches the boot chain?** — FIRM, B9S, ctrnand, or the loader that
   boots the console?
5. **Removal = delete which files?** — the exact delete-list, and
   whether following it provably returns a stock boot (§0.3).

Then: distance from the §0.2 rejected list, §10 axis effects,
engineering cost class, and residual risks.

Cost classes used throughout: **weekend** (days, one lane, no new
infrastructure), **project** (weeks, multiple lanes, new surface to
maintain inside this repo), **fork-maintenance** (an open-ended
obligation that recurs every time an upstream project releases).

---

## 1. Shape 1 — Stock-TID substitution (target: `nfc`)

**What it is:** our module, rebuilt under a stock sysmodule's identity,
placed at `/luma/sysmodules/0004013000004002.cxi`. When PM launches the
stock `nfc` module during HOME load, Luma's loader serves our CXI
instead. Our exheader is passed through verbatim (ROSALINA Claim 4.3/4.4)
— our services, our memory region, our kernel caps — but the TID, the
slot in NS's dependency list, and the service registrations clients
expect all belong to `nfc`.

**Worked precedent:** Wumiibo (LAUNCH §2). It ships exactly this file,
describes itself as *"a rewrite of the 3ds's nfc module"*, requires
Luma ≥13.0 + external FIRMs/modules on, and its documented cost is that
real amiibo figurines stop working while it is installed. NoAmii, its
base, is the same shape. There is **no** known Luma-era third-party
sysmodule running under a novel TID from `/luma/sysmodules/` — every
shipping example substitutes/patches a stock TID or installs CIAs.

### 1.1 What the substitute must implement

This is the part that must not be undersold. Clients do not connect to
"the nfc TID"; they connect to **service names** the nfc module
registers with `srv:`. Under Luma, SM's service-ACL checks are removed
(ROSALINA Claim 3.3), but that only means any process *may* connect —
someone still has to have **registered** the name, or the connect fails.

Three implementation tiers, honestly distinguished:

- **Tier A — registers nothing (capture-only stub).** The module loads,
  stays resident, captures, and never registers the NFC services.
  Consequences: every client that tries to open an NFC session gets a
  "service not registered" failure from `srv:`. What clients *do* with
  that failure is per-client and not fully knowable from source:
  well-behaved clients surface an amiibo error and continue; a client
  that retries in a loop, asserts, or treats NFC-init failure as fatal
  will misbehave in ways we cannot enumerate without hardware testing
  across titles. HOME Menu itself loads nfc as part of its dependency
  set — the load *succeeds* (our process exists and is resident), so
  the dependency-failure path in LAUNCH §5b (parent launch terminated
  on dependency failure, `launch.c:170-182`) is **not** triggered by a
  stub that loads and stays up. It **is** triggered by a substitute
  that crashes on boot or fails to load — see failure modes below.
- **Tier B — registers the services, answers minimally.** Register the
  NFC service name(s), accept sessions, and reply to every command
  with a clean, well-formed "no tag / not available" class error.
  This converts "service missing" (an unusual, poorly-tested path in
  most clients) into "amiibo feature present but no amiibo" (a normal,
  well-tested path — every user who has never tapped an amiibo has
  exercised it). This is meaningfully safer than Tier A and is the
  minimum this memo would put in front of Nate for anything beyond a
  one-shot probe. It requires implementing the NFC IPC surface well
  enough to parse commands and return the right errors — a bounded,
  documented surface, but real work, and it must be maintained against
  the command set clients actually use.
- **Tier C — full NFC reimplementation (Wumiibo's answer).** Serve the
  real protocol, pass real amiibo through (or emulate them, as Wumiibo
  does). At that point the capture module *is* an nfc module that also
  captures. This is the only tier at which "nothing breaks" is true,
  and it is a second product living inside the first one.

**Boot-time dependents:** nfc is in the boot set — per 3dbrew, once
HOME Menu has loaded, all listed sysmodules are running except `mp`,
`ro` and `act` (LAUNCH §1.1, §5b). So the substitute is resident from
HOME load onward, in the BASE/system pool, with `RunnableOnSleep`
semantics it must declare correctly if the stream is to survive
sleep/wake the way NTR-HR's does (DESIGN §5.4's behaviour bar).

### 1.2 §0 pricing — Shape 1 (nfc)

| Line | Verdict |
|---|---|
| SD-only? | **Yes.** One file on SD: `/luma/sysmodules/0004013000004002.cxi`, plus our existing `/3ds-capture/config.txt` (+ runtime `capture.log`). Nothing else is placed. |
| Zero NAND writes? | **Yes.** Install is a file copy to SD. Runtime writes are SD-only by the same code audit that governs every shape (§0.3's standing obligation). No title is installed, no database is touched. |
| Additive-only? | **No — this is the whole question.** As a *file* it is additive (nothing on NAND is modified; the stock nfc CXI on NAND is byte-for-byte untouched). As a *running system* it is not: while the file is present, the stock nfc module **does not run**. Our code occupies its TID, its dependency slot, and its service registrations. |
| Touches the boot chain? | **No.** FIRM, B9S, ctrnand and Luma itself are untouched. It uses a loader feature stock Luma already ships, gated by two config flags the user turns on in Luma's own menu. |
| Removal = delete which files? | Delete `/luma/sysmodules/0004013000004002.cxi` and the `/3ds-capture/` folder, reboot. §0.3's failure-mode property **survives intact**: the file is not there, the loader falls through to normal NAND registration (LAUNCH §1.2), stock nfc runs, stock boot, no trace. Booting without the SD card is equally clean. |

### 1.3 §0.2 rejected-list distance

**Item 3 is the item.** §0.2 item 3 rejects *"Replacing or patching
stock sysmodules in place"* and names HzMod's shape as the example.
Shape 1 does not patch anything in place and does not touch NAND —
but at runtime it **is** a replacement of a stock sysmodule: the stock
module does not run. LAUNCH §4.1's verdict stands and this memo adopts
it verbatim in substance: **GREY — not CLEAN, and nobody should call it
CLEAN.** Whether "in place" in §0.2 item 3 means "the NAND bytes are
modified" (Shape 1 does not) or "a stock component is replaced in the
running system" (Shape 1 does) is a reading only Nate can settle,
because he wrote the line and the reason behind it — the reason being
that a bad replacement converts a removable file into a system problem.
Note the asymmetry the decision text (§9) makes explicit: the
*failure-mode* half of §0.2's reason (removal/recovery is no longer a
file delete) does **not** apply to Shape 1 — removal demonstrably is a
file delete. The *additive-only principle* half (§7 item 3: "one new
file alongside the stock system, never a modification of a stock
component") **does** apply, in spirit if not in NAND bytes.

No other §0.2 item is implicated: not item 1 (no system title is
installed to NAND), not item 2 (no FIRM change), not item 4 (Luma stays
exactly where it already is), not item 5 (nothing at the B9S level).

**This memo does not recommend re-opening item 3 silently.** Shape 1
is only available if Nate explicitly amends or excepts item 3 for
SD-side substitution, on the record, in DESIGN.md — see the decision
text in §9.

### 1.4 What breaks while installed

- **Amiibo / NFC: dead or degraded, by tier.** Tier A: NFC clients fail
  at session-open (behaviour per client, unenumerated). Tier B: amiibo
  features present-but-empty — games see "no tag" forever. Tier C:
  nothing breaks, at Tier C's cost. In **all** tiers below C, real
  amiibo figurines do not work while the file is present. Wumiibo's
  documentation states this cost plainly for its own install; our test
  cards and product copy would have to do the same.
- **Anything else that depends on nfc indirectly** inherits the above.
  There is no other known consumer class of the nfc module — its
  surface is amiibo/NFC and nothing else, which is precisely why it is
  the recommended target.
- **Nothing else in the system is displaced.** Every other stock
  sysmodule runs as stock. Input (hid), display (gsp), networking
  (nwm/soc) are untouched as processes; our module only *reads* display
  state through the grant-free mechanisms above.

### 1.5 Failure modes

1. **Substitute fails to load or crashes during boot-window.** PM's
   dependency loader terminates the *parent* launch on dependency
   failure (LAUNCH §5b). For a HOME-dependency module, a load failure
   risks a broken HOME boot **for that boot**. Recovery is still the
   §0.5 delete-and-reboot (or boot without SD) — the console is never
   bricked, because nothing on NAND changed — but "delete a file from
   a console that isn't reaching HOME" means an SD reader on a PC.
   That is a worse afternoon than any other shape's failure, and it is
   the single strongest argument for the probe-first discipline: the
   substitute must be proven to load and stay resident in the `.3dsx`/
   dev-unit stages before it is ever placed under a boot-set TID.
2. **Substitute loads, then crashes mid-session.** PM treats it as a
   dead sysmodule; NFC clients fail from that point; capture stops.
   The console otherwise continues (nfc is not on any other module's
   critical path). Reboot restores it (or delete the file).
3. **Substitute hangs (does not crash).** Worst realistic case for
   Tier A: a client blocking on an NFC call that will never be answered
   because no service is registered — actually no: unregistered-service
   connects *fail fast* in `srv:`; the hang shape requires Tier B done
   badly (a registered service that accepts a session and never
   replies). Tier B must therefore reply to *every* command, including
   unknown ones, with an error — never silence.
4. **Luma config flags off / Luma <13.0.** The file is simply never
   opened and stock nfc runs. Silent non-function, not breakage — the
   module's absence is detectable only by the viewer not finding a
   stream, which the §4.2 discovery stack already handles as "no
   console found."

### 1.6 §10 axes — Shape 1

This is the **only** shape that can hit the §10 targets as written:

- **Autostart (§10.3(5), DESIGN §4a):** full win available — 2 steps
  (power on, open Witness Capture tab), picture ≤60 s from power-on.
  nfc launches during HOME load, so the module is up before any title.
- **HOME presence (§4b):** full win — resident before HOME finishes
  loading, present in HOME, applets, and every title.
- **Both screens (§10.3(4)):** unaffected by vehicle — the capture
  mechanisms read both PDC register sets; R0 target (30 top / 10
  bottom) stands or falls on the §4.1 budget, not on this shape.
- **Setup friction:** one-time setup grows by the two Luma config
  flags (a Luma-menu step the §0.4 "3 files copied" count did not
  include) and, honestly, by the amiibo warning. Per-session friction
  is the target's 2 steps.
- **Discovery, latency, quality, stability, game cost, audio:** all
  vehicle-neutral; they are properties of the module and protocol,
  which are identical in every shape that can host the module at all.

### 1.7 Engineering cost and residual risks

- **Cost class: project.** Tier B (the minimum shippable tier) is a
  real IPC service implementation plus the capture module, plus a
  hardware matrix over NFC-touching titles. Tier A is a **weekend** —
  and is the right scope for the *probe* package only. Tier C is a
  second project (Wumiibo is a whole repo) and is **not** recommended
  as part of this product; if amiibo support is ever wanted alongside
  capture, that is a separate decision.
- **Residual risks:** (i) unenumerated client behaviour under Tier A/B
  in titles nobody tested — mitigated by Tier B's "normal empty
  amiibo" posture, never fully eliminated; (ii) a future system or
  Luma update changing nfc's expected surface — our substitute does
  not update when stock does, so an OS update can silently widen the
  gap (the file also *pins* the old behaviour until we ship a new
  CXI); (iii) user confusion — a file named by a raw TID in
  `/luma/sysmodules/` is indistinguishable from Wumiibo's file, and
  installing both is impossible (same path): users who want Wumiibo
  *and* capture cannot have both at once. That collision must be
  documented, not discovered.

### 1.8 Alternate TID targets

**Alternate 1 — `qtm` (`0004013000004202.cxi`, the N3DS-bit-cleared
form of `0004013020004202`).** The only N3DS-specific module
auto-loaded at boot (LAUNCH §5b). Arguments for: our product is
N3DS-only anyway, so an N3DS-only target costs nothing in reach; qtm
(face tracking / super-stable 3D) is arguably less missed than amiibo
by this user. Arguments against, which win: qtm is **earlier and more
HOME-adjacent** than nfc; its clients are the HOME Menu's and games'
head-tracking paths, so a Tier-A stub's failure modes land in the
shell itself rather than in an optional peripheral feature; there is
**no shipping precedent** — no Wumiibo-for-qtm proving the shape
survivable across titles; and "super-stable 3D silently off" is a
degradation users feel in every game without ever connecting it to
our file, whereas dead amiibo announces itself exactly where it
happens. **Verdict: second candidate, only if nfc surprises on
hardware (LAUNCH §6.3 says the same).**

**Alternate 2 — `mp` (`0004013000002A02.cxi`).** Arguably better on
breakage alone: local-multiplayer plumbing is used rarely, and nothing
in single-player HOME/game flow needs it. But mp is **on-demand only**
(3dbrew, via LAUNCH §5b) — it is not boot-resident, so capture would
start late or never in exactly the single-player use that is the
product's main case. Low breakage, fails the product. **Verdict:
rejected as a target; listed so the trade is on the record.**

**Explicitly not targets** (LAUNCH §5b, adopted here): `hid`
(all input; only survivable as a patched original — Rehid — never a
foreign replacement), `ns` (it *is* the launcher of everything; also
the only way to edit the boot list, and the clearest §0.2 violation
available), `ro` (CRO loading; catastrophic if it loads mid-game-
launch, and on-demand anyway), `act` (NNID services; Pretendo patches
it rather than replacing it, which is the hint). None of these is
priced further because none should be offered.

---

## 2. Shape 2 — Dependency launch via a title we ship (the BootNTR-ritual shape)

**What it is:** a CIA launcher app whose exheader dependency list
names our novel TID. When the user launches the app, PM's
`LaunchApp` (always `LOAD_DEPENDENCIES`, LAUNCH §4.3) launches
`/luma/sysmodules/00040130000CAA02.cxi` from SD as a dependency. The
mechanism is real and source-proven — PM's dependency loader never
checks the hardcoded `MEDIATYPE_NAND` before the loader tries the SD
CXI (LAUNCH §4.3). Two identity notes: the TID **must** end in `02`
(`…caa02`, not the current `…caa01`) for consistency with every stock
sysmodule and the dependency-entry convention, and the `.3dsx` route
to this shape is **closed** — Luma's hbldr overwrites every 3dsx's
dependency list with its own fixed stock list (LAUNCH §4.3.2). Only an
installed CIA can declare the dependency.

### 2.1 The lifetime trap (the price that kills it as a product)

Dependency-launched processes are flagged `PROCESSFLAG_AUTOLOADED`,
and PM terminates dependencies that no running process lists any more
(`termination.c`, LAUNCH §4.3.3). Concretely:

- The user launches our launcher → capture module starts.
- The user starts any game → **the launcher app terminates** (that is
  how 3DS application switching works) → PM terminates our module as
  an unused dependency → **the stream dies at the exact moment the
  user starts doing the thing they wanted to stream.**
- Keeping the module alive requires the declaring process to stay the
  running application forever — which means no game can start. There
  is no second, always-running declarer available to us: HOME and NS
  are stock, and we cannot add ourselves to their lists without
  Shape 1 applied to NS (rejected above) or NAND edits (§0.2 item 1).

Workarounds and why they don't rescue it: a launcher that launches the
module and then itself launches the game (a chain-launcher) still
terminates when the game takes over as the running application, unless
the *game's* dependency list names us — it doesn't, it's stock/commercial.
A module that, once launched, re-parents itself is not a mechanism PM
offers. This is not a bug to be fixed; it is PM working as designed.

### 2.2 §0 pricing — Shape 2

| Line | Verdict |
|---|---|
| SD-only? | **Mostly.** The CXI is on SD. The launcher CIA **installs** — to SD media for an application title (not a NAND system title), but "installs" means title database entries and an installed-title footprint, which §0.4 currently forbids outright ("No CIA anywhere"). |
| Zero NAND writes? | **Technically yes for system NAND** (an SD-installed application does not write ctrnand system titles), but the install writes title-management state and breaks §0.4's contract as written. DESIGN amendment + Nate's OK required (LAUNCH §4.3.3(ii)). |
| Additive-only? | **Yes.** Nothing stock is replaced, patched, or shadowed. The stock system runs entire; we add a process PM launched legitimately. The cleanest line in this memo after Shape 6. |
| Touches the boot chain? | **No.** |
| Removal = delete which files? | Delete `/luma/sysmodules/00040130000CAA02.cxi`, delete `/3ds-capture/`, **and uninstall the launcher title** (HOME-menu title management, not a file delete). Removal is no longer the §0.5 three-step file procedure — it has an uninstall step in it. Still fully reversible, still no trace after, but the §0.3 story changes shape. |

### 2.3 §0.2 distance

**No §0.2 item is re-opened.** Item 1 rejects installing custom/modified
**system titles to NAND**; an SD-installed application launcher is
neither a system title nor on NAND. The collision is with **§0.4**
(the file list / "No CIA anywhere") and with DESIGN §4(a)/§7's product
definition — a §0.4 amendment, which is a lesser and cleaner ask than
a §0.2 exception. This memo flags it as an amendment, not a re-opening.

### 2.4 §10 axes — Shape 2

- **Autostart:** **lost.** Manual launch after every boot — the
  BootNTR ritual DESIGN §1.4.1/§4(a) was written to reject. Setup
  friction goes from the 2-step target to NTR-class 6 steps.
- **HOME presence:** **partial and inverted.** The module can be present
  in HOME *after* the launcher runs and *until* the first game starts —
  i.e. it captures the HOME menu only in the window where the user is
  about to leave it, and captures **no title at all** (the lifetime
  trap). That is worse than NTR on the axis that matters: NTR at least
  captures the game.
- **Both screens / other axes:** moot for titles (never present);
  fine for the HOME-only window.

### 2.5 Cost and residual risks

- **Cost class: weekend-to-project** for the launcher + dependency
  plumbing — cheap to build, which is exactly the trap: it demos well
  (stream from HOME!) and fails the first time anyone starts a game.
- **Residual risks:** the TID-ends-in-`01` PM-panic trap applies to the
  sibling Shape 6, not to this path (dependency launch skips the
  `LaunchTitle` wrapper check, LAUNCH §4.4) — but the rename to `…02`
  should happen regardless, everywhere, so no future path inherits the
  landmine. Main risk is strategic: shipping this shape spends the
  project's credibility on a product that is BootNTR with extra steps
  and a worse ending.

**Verdict: priced, not recommended as the product.** It remains a
legitimate *instrument* (a way to get the module running on hardware
for a HOME-only test without touching §0.2), and the decision text
offers it only in that framing.

---

## 3. Shape 3 — 3GX per-title plugin

**What it is:** a `.3gx` plugin in `/luma/plugins/<TID>/` (or
`default.3gx`), loaded by Rosalina's plugin loader (`plg:ldr`) into
each game/application process as it is created (LAUNCH §4.5). Our
capture code runs **inside the title's process**, per title, starting
when the title starts and dying when it dies. This is the
CTRPluginFramework / NTR-plugin shape, and it is a genuinely clean
mechanism — the plugin loader is a stock Luma feature designed for
exactly this kind of SD-resident code.

### 3.1 §0 pricing — Shape 3

| Line | Verdict |
|---|---|
| SD-only? | **Yes.** Plugin file(s) under `/luma/plugins/` on SD, plus `/3ds-capture/`. Nothing installed. |
| Zero NAND writes? | **Yes.** |
| Additive-only? | **Yes.** Nothing stock is replaced or shadowed. (Honest nuance: the plugin executes *inside* a stock/commercial process — it adds code to a running title rather than adding a process beside the system. That is injection in the literal sense, the thing DESIGN §7.1 rejects as a *model* — but it touches no stock file and no NAND byte.) |
| Touches the boot chain? | **No.** |
| Removal = delete which files? | Delete the `.3gx` file(s) under `/luma/plugins/` and `/3ds-capture/`, reboot (or just close the title). §0.3 property fully intact — the cleanest removal in this memo alongside Shape 4. |

### 3.2 §0.2 distance

**No §0.2 item is implicated.** The conflict is with **§7 item 1**
("No per-title plugins or injection — that is NTR's model") — a design
choice, not a safety rejection. Re-opening §7.1 is Nate's call but it
is a product-identity call, not a safety-line call, and the decision
text prices it as such.

### 3.3 What it can and cannot ever do (§10 axes)

**Can:** capture both screens of the title it is inside (the bit-31
window and VRAM mapping are per-process facilities — NTR proves
in-process capture works); use the title's larger memory/CPU envelope
instead of the BASE pool (this is how NTR-HR buys its frame rates —
with the title's cores, which DESIGN §7.6 forbids us to spend);
survive game switches only in the sense that a fresh copy loads into
the next title.

**Cannot ever, structurally** (LAUNCH §4.5 — these are properties of
the loader, not gaps to engineer around):

- **No HOME menu.** The plugin loader only fires for `0x00040000`-
  category application processes. Before the first title launches
  there is no plugin anywhere. The boot-to-game path — DESIGN §4(b)'s
  core promise — is uncapturable in this shape.
- **No applets, no sysmodules, no system surface.** Same reason.
- **No continuity.** The stream dies with each title and restarts with
  the next; "switch games without dropping the stream" (NTR-HR's bar,
  DESIGN §5.4) is unachievable as a single session.
- **No autostart.** Nothing runs at boot; capture exists only inside a
  running title the user started. (Per-session friction is actually
  *good* once installed — zero extra steps, the plugin just loads —
  but §10.3(5)'s target counts console-off → picture, and the HOME
  portion of that path is dark.)
- **Per-title compatibility returns.** Every title is a new process
  with its own memory layout and quirks; NTR's per-title
  incompatibility list (§1.4.3) is this shape's tax, paid forever.

**Frame rate / game cost:** the one axis where this shape beats the
sysmodule shapes on paper — it may spend the title's resources. §7.6
and §4.1 forbid exactly that trade. A 3GX capture that obeys our
budget inside a title is possible, but then it has the sysmodule's
performance with none of the sysmodule's coverage.

### 3.4 Cost and residual risks

- **Cost class: project.** The plugin SDK/CTRPF surface, per-title
  testing, and a plugin-specific build of the capture/encode/stream
  stack. Ongoing per-title compatibility work is a permanent tail.
- **Residual risks:** plugin-loader version pairing (the BootNTR
  history in §1.4.4 is this tax's precedent); conflicts with other
  plugins a user runs (only one plugin slot per title in practice);
  anti-tamper/online titles reacting to in-process code — a risk class
  the sysmodule shapes do not carry at all.

**Verdict: a real, clean fallback that delivers a different, smaller
product** — "NTR, but ours and in-budget." Priced for completeness;
recommended only if Nate decides HOME/boot coverage is negotiable,
which contradicts the mandate as given ("the whole console, like a
capture card").

---

## 4. Shape 4 — Launcher app that stays foreground (the spike, productised)

**What it is:** an ordinary homebrew app (`.3dsx` via Homebrew Launcher,
or a CIA) that captures **its own screens** and streams them — Spike #2's
shape, polished into a product. It uses the grant-free mechanisms from
inside its own process, where they are least contested: its own
framebuffers are the easiest framebuffers in the world to read.

### 4.1 §0 pricing — Shape 4

| Line | Verdict |
|---|---|
| SD-only? | **Yes** (`.3dsx` form: files under `/3ds/` on SD, nothing installed. CIA form: SD-installed application — same §0.4 caveat as Shape 2; the `.3dsx` form avoids it entirely.) |
| Zero NAND writes? | **Yes.** |
| Additive-only? | **Yes, completely.** It is an app. Nothing stock is even aware of it. |
| Touches the boot chain? | **No.** |
| Removal = delete which files? | Delete the app's files under `/3ds/` (and `/3ds-capture/`); CIA form adds the uninstall step. §0.3 property trivially intact. |

### 4.2 §0.2 distance

**None.** This is the only shape with zero distance to travel on every
§0 line simultaneously. It is also, not coincidentally, the shape that
delivers the least.

### 4.3 §10 axes — Shape 4, honestly

- **Autostart:** no. Manual launch, and capture exists only while it runs.
- **HOME presence:** **none.** It captures itself. It cannot capture
  HOME (it *replaces* HOME as the foreground while it runs), cannot
  capture any game, any applet, or the boot path. The §10.4 claim
  "system-level coverage" scores **zero** in this shape.
- **Both screens:** yes — its own two screens, which is why the spike
  is valuable: it proves grab + JPEG + transport + viewer + discovery
  end-to-end (DESIGN Phase 0) and calibrates the encode factor that
  sets the real ladder (§10.3(1)).
- **Everything else:** the protocol, viewer, and discovery work is
  identical and reusable in every other shape. Nothing built for this
  shape is wasted; it is the on-ramp, not the destination.

### 4.4 Cost and residual risks

- **Cost class: weekend** (it substantially exists — Spike #2 is built
  and packaged). Productising is polish, not research.
- **Residual risks:** one, and it is rhetorical, not technical: that a
  working spike gets described — by us — as "streaming works." DESIGN
  Phase 0 already forbids that sentence. This shape captures an app
  showing a test pattern. Calling it capture-card-for-the-console
  would be the HzMod-style overclaim this project exists to avoid.

**Verdict: keep as the proving vehicle and the fallback demo; do not
ship as the product.** If every other shape is refused, the honest
product statement for Shape 4 is "a screen-streaming homebrew app,"
and Nate should hear it stated that plainly before choosing it.

---

## 5. Shape 5 — Custom Luma build with capture integrated, Rosalina-style

**What it is:** fork Luma3DS, integrate the capture module the way
Rosalina is integrated — as a built-in module inside the FIRM payload
Luma assembles — and ship our `boot.firm` in place of stock Luma's
`boot.firm` on the SD card root. Rosalina is the existence proof that
this position can capture both screens anywhere including HOME
(ROSALINA §1, DESIGN §3.1): it is a KIP (PID 5), resource-limit-exempt,
registered with FS access `0xFFFFFFFF`, and its capture rides the
kernel extension it ships with. Integrating the same way gets every
one of those properties **by construction** — no substitution, no
dependency games, no plugin limits. It is, technically, the best seat
in the house. The price is entirely in §0 and in maintenance.

### 5.1 The §0 line it walks, stated exactly

`boot.firm` on Nate's consoles is an **SD-card file** — B9S loads it
from SD. Swapping it is an SD-card file operation, and restoring stock
Luma is putting the stock `boot.firm` file back. Those two facts are
true, and they are the strongest form of the case for this shape.
They do not settle it, because §0.2 was written about **what a thing
is**, not only where its bytes sit:

- **§0.2 item 2 — "Patched or custom FIRM. Rejected: FIRM is the boot
  chain."** A custom Luma build's `boot.firm` **is** a custom FIRM
  payload. It is the file B9S chainloads; its contents are what boots
  the console. That it arrives by SD and is restorable by SD makes the
  *failure mode* gentler than a NAND FIRM write — a bad `boot.firm`
  on SD is recoverable by swapping the file on a PC, and B9S itself is
  untouched — but the item's text rejects the category, and its reason
  ("touching it converts a bad module into a potentially unbootable
  console") applies in weakened-but-real form: a bad build means the
  console does not boot *until the file is swapped back*, which for a
  user without a PC/SD reader at hand is indistinguishable from a
  brick for that evening.
- **§0.2 item 5 — "Anything at the B9S level. Rejected: out of scope
  entirely. This project does not touch the boot chain at any layer."**
  Replacing the payload B9S loads is operating **at** the boot chain's
  payload layer, even though B9S itself is unmodified. This is the
  harder of the two collisions: item 5's wording ("at any layer")
  appears written to foreclose exactly the "but we only changed the
  SD file" argument.
- **§0.2 item 4** (ctrnand-resident Luma fork) is **not** implicated —
  this shape keeps Luma on SD where it already lives. Item 1 and item
  3 are not implicated either (no system titles installed; no stock
  sysmodule replaced — Rosalina-position modules are additive to the
  sysmodule set, which is the one §0 virtue this shape has over
  Shape 1).

So Shape 5 requires Nate to **re-open two rejected items (2 and 5)**,
against Shape 1's one grey reading of one item (3). **This memo does
not recommend re-opening either silently, and §9's decision text names
both items if this shape is offered at all.**

### 5.2 §0 pricing — Shape 5

| Line | Verdict |
|---|---|
| SD-only? | **Yes, literally.** `boot.firm` (replaced file, SD root), plus `/3ds-capture/`. No other placement. But note what "replaced file" means here: unlike every other shape, the file being replaced is **not ours and not additive** — it is Luma's own boot payload. The SD root after install contains *our firmware*, not Luma's. |
| Zero NAND writes? | **Yes.** Nothing writes NAND at install or (by audit) at runtime. |
| Additive-only? | **No.** It replaces the boot payload wholesale. Inside the running system the capture module is additive, but the *package* is a replacement of the single most load-bearing file on the card. |
| Touches the boot chain? | **Yes — by definition.** It *is* the boot chain's payload. B9S is untouched; everything B9S loads is ours. |
| Removal = delete which files? | Restore stock `boot.firm` (the user must have kept it / re-download it — removal now depends on an **external file the package does not contain**, unlike every other shape's self-contained delete-list), delete `/3ds-capture/`, reboot. Workable, and SD-only — but §0.3's "delete our files and you are stock" becomes "replace our file with the original you kept," a weaker and more error-prone property (wrong-version stock `boot.firm` is a new failure mode we would be introducing). |

### 5.3 §10 axes — Shape 5

If built, it wins everything Shape 1 wins, plus: no amiibo cost, no
substituted-service surface to maintain, KIP-level resource exemption
(the §5.3 pool question evaporates), and Rosalina-grade certainty on
the capture facilities (it would use them from the same position
Rosalina does — ROSALINA §6's two empirical caveats, bit-31
dereferenceability and SVC 0x80 dispatch from a *launched* process,
both disappear for a KIP). **Autostart: full. HOME: full. Both screens:
full.** It is the technically maximal shape. That is precisely why it
must be priced carefully: it is the shape a purely technical ranking
picks, and the shape §0 was written to keep us from drifting into.

### 5.4 The maintenance price (the recurring cost)

- **Cost class: fork-maintenance — the only one in this memo.** Luma
  is actively developed. Every Luma release (features, bug fixes,
  new-firmware support — the thing that keeps a CFW console working
  across Nintendo updates) must be merged into our fork, rebuilt,
  re-verified, and re-shipped before Nate can take it, or Nate's
  consoles pin to our last fork build and fall behind stock Luma.
  The 3GX-loader fork of Luma is the standing precedent for this tax
  (DESIGN §1.4.4: BootNTR users needed "the Luma3DS 3GX Loader build"
  instead of official Luma — version pairing as a permanent
  condition). We would be volunteering to become a Luma distributor.
- **Blast radius of a fork bug** is the whole console's boot, not one
  module — every fork build is a boot-chain release and would need
  boot-chain-grade testing on the dev unit before any other console.
- **Support confusion:** every future Luma issue on Nate's consoles
  starts with "is this stock Luma behaviour or our fork?" — a
  diagnostic tax paid on unrelated problems, forever.

### 5.5 Residual risks

Fork drift (above); a bad build's no-boot-until-file-swap failure
(§5.1); the graduation gate (§6.3) becoming nearly unpassable in
spirit — putting a custom boot payload on the **red XL** is the exact
category of thing the red-unit rule exists to prevent, so this shape
plausibly never graduates, stranding the product on the dev unit;
and precedent risk inside the project: once the boot chain is an
acceptable surface for capture, it becomes an acceptable surface in
every future argument. §0.2 item 5 reads like a line drawn against
exactly that drift.

**Verdict: advise against, even if offered** (see §8). Technically
maximal, categorically the most expensive in §0 currency (two rejected
items), and the only shape whose cost is paid forever.

---

## 6. Shape 6 — Direct `pm:app` LaunchTitle of the novel TID (LAUNCH Path D)

**What it is:** the remaining shape LAUNCH classified **CLEAN** that
§§2–3 don't already cover. Some already-running process with a
`pm:app` session — a homebrew app, or in principle a 3GX plugin inside
a game — calls `LaunchTitle` for our novel TID, and the loader serves
our SD CXI for it (LAUNCH §4.4). No dependency list, no substitution,
no installed declarer: a direct launch request for a TID that exists
only as an SD file. Under Luma, SM's ACL removal means the caller
need not be a stock title.

### 6.1 The panic trap (must be stated first)

`LaunchTitle`'s wrapper **panics PM** (`panic(4)`) when launching a
`00040130` TID whose low byte ≠ kernel core version (2) — *"Panic if
launching SAFE_MODE sysmodules or applets"* (LAUNCH §4.4). **Our
current TID ends in `01`. A direct LaunchTitle of `00040130000caa01`
would panic PM.** The fix is the rename to `00040130000caa02` — the
same rename Shape 2 wants — and it should be made unconditionally,
whatever shape is chosen, so the landmine exists in no future build.
(The dependency path, Shape 2, skips this wrapper check; this shape
walks straight into it. As packaged today, Shape 6 is not merely
unusable, it is dangerous — a PM panic is a system-level crash, on the
dev unit only if we are disciplined, but a crash by design until the
TID is fixed.)

### 6.2 §0 pricing — Shape 6 (assuming the `…02` rename)

| Line | Verdict |
|---|---|
| SD-only? | **Yes.** CXI on SD under its own TID filename (`00040130000CAA02.cxi`), plus `/3ds-capture/`. The *caller* is the variable: a `.3dsx` caller keeps the whole package install-free; a CIA caller imports Shape 2's §0.4 caveat. |
| Zero NAND writes? | **Yes** (`.3dsx`-caller form). |
| Additive-only? | **Yes.** Nothing stock is replaced, patched, or shadowed; PM launches a genuinely new process under a genuinely new TID. tied with Shape 2 for the cleanest additive line, without Shape 2's install. |
| Touches the boot chain? | **No.** |
| Removal = delete which files? | Delete `/luma/sysmodules/00040130000CAA02.cxi`, the caller's files, and `/3ds-capture/`; reboot. §0.3 property intact. A module launched this way is **not** an autoloaded dependency, so PM does not auto-terminate it when the caller exits — it lives until it exits itself or the console reboots. That single property is what separates this shape from Shape 2. |

### 6.3 §0.2 distance

**None.** No rejected item is implicated, no §0.4 amendment is needed
in the `.3dsx`-caller form (the caller's files join the §0.4 list,
which is a list update, not a contract change). This and Shape 3 are
the fully-CLEAN shapes in LAUNCH's classification, and this one keeps
our own identity and process — which Shape 3 does not.

### 6.4 §10 axes — Shape 6

- **Autostart:** **no.** Something must already be running to ask.
  Boot → HOME happens with no capture module present. This is the
  shape's defining loss, and no caller trick removes it: every
  possible caller (homebrew app, plugin) is itself launched after
  boot, by the user or by a title.
- **HOME presence:** **conditional — and this is the interesting
  part.** If the caller runs early (user opens Homebrew Launcher /
  a small launcher app from HOME, taps "start capture"), the module
  starts, the user returns to HOME, and — because the module is a
  free-standing launched process, not a dependency — **it stays
  resident across HOME → title → HOME for the rest of the session.**
  Unlike Shape 2, starting a game does **not** kill it. So Shape 6
  delivers HOME presence and every-title presence for the whole
  session *after one manual tap per boot*. It is BootNTR's ritual
  reduced to its minimum: one tap, then the full product for the
  session. (Caller-via-plugin variant: capture begins at first game
  launch instead — HOME-before-first-game is dark, and the session
  property is the same thereafter. The app-caller variant is strictly
  better and is the one priced here.)
- **Both screens / discovery / quality / game cost:** vehicle-neutral,
  identical to Shape 1 once resident. The §4.1 budget applies in full
  (it is a real BASE-pool sysmodule once launched).
- **Setup friction:** per-session = power on → open launcher → tap
  start → open Witness tab ≈ **4 steps**, picture well within 60 s of
  the tap. Worse than the 2-step target, better than NTR's 6, and —
  unlike Shape 2 — the steps actually buy the whole session.

### 6.5 Cost and residual risks

- **Cost class: weekend-to-project.** A minimal caller app (it does
  one IPC call and exits or idles), the TID rename, and hardware
  verification of the two open empirical questions: does PM in fact
  keep a directly-launched sysmodule resident across application
  switches (source says nothing terminates it — but "nothing in the
  source kills it" and "proven alive after 10 game switches" are
  different evidence), and does it survive sleep/wake as declared.
- **Residual risks:** (i) session-scoped by construction — a reboot
  silently returns the console to no-capture, and a user who forgets
  the tap gets no stream and a "console not found" viewer (mitigated,
  not solved, by the viewer's plain-language state per §10.5/G8's
  spirit); (ii) the caller is one more moving part than Shape 1;
  (iii) if the residency assumption fails on hardware, this shape
  degrades into Shape 2's trap and must be re-priced — the dev-unit
  test that settles it is cheap and should be run before any product
  commitment is made on this shape.

**Verdict: the strongest CLEAN shape.** It gives up exactly one
product property (boot-automatic start) and keeps every other one,
at zero §0.2 cost. It is the recommendation if Nate holds §0.2 item 3
as written (§8).

---

## 7. Comparison table

| | 1 · Substitution (nfc) | 2 · Dependency CIA | 3 · 3GX plugin | 4 · Foreground app | 5 · Custom Luma | 6 · Direct LaunchTitle |
|---|---|---|---|---|---|---|
| §0 verdict | **GREY** (§0.2.3 reading) | CLEAN files, §0.4 amendment | CLEAN (§7.1 conflict) | CLEAN | **Re-opens §0.2.2 + §0.2.5** | **CLEAN** |
| SD-only | Yes | Mostly (install) | Yes | Yes | Yes (replaces Luma file) | Yes |
| Zero NAND writes | Yes | Yes* | Yes | Yes | Yes | Yes |
| Additive-only | **No** (runtime) | Yes | Yes | Yes | **No** (boot payload) | Yes |
| Boot chain touched | No | No | No | No | **Yes** | No |
| Removal | Delete 1 file + folder | Uninstall + deletes | Delete files | Delete files | Restore stock boot.firm + deletes | Delete files |
| Autostart | **Yes** | No | No | No | **Yes** | No (1 tap/session) |
| HOME presence | **Yes, from boot** | Until first game | **Never** | Never | **Yes, from boot** | Yes, after the tap, all session |
| Captures titles | Yes | **No** (killed) | Yes, per-title | No (itself only) | Yes | Yes, after the tap |
| Both screens | Yes | HOME only | Yes (in-title) | Own only | Yes | Yes |
| Per-session steps (§10 target: 2) | **2** | 6, and fails | ~3 (dark HOME) | ~4 (itself only) | **2** | ~4 |
| What breaks | Amiibo/NFC | — (product fails instead) | Per-title compat | — | Boot if build is bad | PM panic if TID stays `…01` |
| Cost class | Project (Tier B) | Weekend–project | Project + compat tail | Weekend | **Fork-maintenance** | Weekend–project |
| Precedent | Wumiibo (shipping) | BootNTR (shape) | NTR/CTRPF | Our Spike #2 | Rosalina (position) | None shipping |

\* Shape 2's "yes" is for system NAND; it still installs a title and
breaks §0.4 as written.

---

## 8. Recommendation

**Put Shape 1 (substitution of `nfc`, Tier B) in front of Nate first.**

Why, in order:

1. **It is the only shape that delivers the product Nate actually
   ordered** — boot-started, HOME-present, both screens, 2-step
   sessions (§10.3(5)) — without touching NAND, FIRM, B9S, or ctrnand,
   and with §0.3's failure-mode property (delete one SD file → stock
   boot) **fully intact**. Every other shape either re-opens more of
   §0.2 (Shape 5), or delivers a smaller product (Shapes 2, 3, 4), or
   gives up autostart (Shape 6).
2. **Its §0 cost is a reading, not a breach of the safety mechanism.**
   §0.2 item 3's underlying fears are (a) NAND modification and
   (b) recovery stopping being a file delete. Shape 1 has neither.
   What it has is a stock module not running while our file is
   present — a real cost, priced in §1.4 as "amiibo is dead while
   installed," bounded to the narrowest, latest, least-central
   boot-set module there is, with a shipping precedent (Wumiibo)
   proving the shape survivable in the wild.
3. **Its unknowns are hardware questions, not design questions.**
   Tier B's service surface is documented; client behaviour under it
   is testable on the dev unit; the probe (Tier A) is a weekend and
   retires the load/residency risk before any product commitment.

**The fallback to name in the same breath: Shape 6.** If Nate reads
§0.2 item 3 as covering runtime shadowing — a reading this memo
considers entirely defensible — then Shape 6 is the recommendation:
fully CLEAN, our own TID (renamed `…caa02`), resident for the whole
session after one tap per boot, giving up only autostart. The choice
between Shape 1 and Shape 6 **is** the decision; everything else in
this memo is pricing around it.

**Shapes I advise against even if Nate offers them:**

- **Shape 5 (custom Luma / Rosalina-position integration).** It
  re-opens **two** rejected items (§0.2.2 custom FIRM and §0.2.5
  boot chain at any layer) to buy properties Shape 1 already delivers,
  converts the project into a permanent Luma fork distributor, makes
  every future boot a boot-chain release, and in practice never
  graduates to the red XL under §6.3. If Nate offers it, the honest
  reply is that the same product is available for one grey reading
  (Shape 1) or one tap (Shape 6) — the fork buys nothing worth its
  price.
- **Substitution of `ns` or `hid`** (priced only to be refused in
  §1.8): `ns` substitution is the maximal §0.2 violation available and
  puts the launcher of everything under our code; `hid` substitution
  puts all input under a foreign replacement. Neither should be built
  even as an experiment on the dev unit — a failure there teaches
  nothing the nfc probe doesn't, at categorically worse blast radius.
- **Shape 2 as a product** (as opposed to a test instrument): it is
  BootNTR's ritual plus a lifetime trap that kills the stream when the
  first game starts. Shipping it would spend the project's "better
  than every other way" claim (§10) on a shape that is, on the axes
  that define the product, worse than the rival it replaces.
- **Installing the module as a system title (HzMod's shape, LAUNCH
  Path G)** is not priced as a shape because §0.2 item 1 and §0.4
  reject it by name and nothing in the situation has changed that.
  It is listed here so the refusal is on this memo's record too.

**Regardless of the decision:** rename the novel TID to
`00040130000caa02` in every future build and document (the `…01`
ending is a PM-panic landmine on the LaunchTitle path and matches no
stock convention), and correct DESIGN.md §0.3/§0.4/§3.1's claim that
Luma scan-and-loads `/luma/sysmodules/` — it is false, and every
future lane should stop inheriting it.

---

## 9. THE DECISION TEXT — for Nate, verbatim

The block below is written to be pasted into a report to Nate
unchanged. It is the whole ask; nothing outside it is required to
understand the decision.

---

> **3DS CAPTURE — a decision I need from you before anything else is built**
>
> The capture itself is fine. We know how to read both screens without
> asking the system for permission — that part is proven on paper and
> is being tested in a normal homebrew app, no decision needed.
>
> The problem is getting our capture program *started*. I assumed Luma
> scans a folder on the SD card at boot and runs whatever it finds
> there. It doesn't — I checked Luma's actual source code. Luma only
> ever *swaps* a file in for a system program that was already going
> to run. A brand-new program like ours, with its own name, is never
> started by anything. So the program as designed would sit on the SD
> card forever and never run. That's on me — the design was built on
> that wrong assumption.
>
> There are two honest ways forward, and they differ in exactly one
> thing: whether capture starts by itself when you power the console
> on.
>
> **Option A — capture replaces the amiibo program while it's
> installed.** Our program goes on the SD card under the amiibo
> program's (NFC's) identity, so the system starts it at boot like it
> always starts that program. You get the full thing: power on, open
> the viewer, both screens, HOME menu and every game, no steps.
> While our file is on the card, **amiibo stops working** — tap a
> figure and nothing happens (our program will answer "no amiibo
> there" cleanly so games don't hang). Delete one file off the SD
> card and reboot, and the console is completely stock again, amiibo
> back, no trace — that safety property is fully intact, and nothing
> is ever written to the console itself. A program called Wumiibo
> already ships exactly this way. **The catch:** your safety rules
> say "never replace a stock system program," and while this doesn't
> touch anything on the console itself (it's one removable SD file),
> the stock amiibo program genuinely does not run while ours is
> there. Whether that counts as "replacing" under your rule is your
> call — I won't word-game it. Choosing A means you amend that one
> rule to allow replacing a stock program's *job* via a removable SD
> file, as long as nothing on the console is modified and deleting
> the file restores stock. That amendment would be written into the
> design doc, for this program and this one system program (NFC)
> only.
>
> **Option B — one tap per boot, nothing replaced, no rules bent.**
> Our program keeps its own identity and breaks none of your rules —
> nothing stock is replaced, patched, or shadowed, and removal is
> still just deleting files. The cost: after each power-on, you open
> a small launcher once and tap "start capture" (about the effort of
> opening any app). From that tap onward it stays running for the
> whole session — HOME menu, every game, game switches, all of it,
> both screens. Forget the tap and there's simply no stream until you
> do it. Choosing B means accepting that "starts by itself at power-on"
> comes off the product's promise list, permanently — everything else
> on the list stays.
>
> **What I'm recommending:** A, because it's the only option that
> delivers the capture-card behaviour you asked for, the thing it
> costs (amiibo, only while installed) is small and reversible in
> seconds, and the safety property you actually care about — nothing
> on the console, delete the file and it's stock — survives
> completely. But B is a genuinely good product too, and if "never
> replace a stock program, period" is the rule as you meant it, B is
> the answer and I won't argue.
>
> **Two things I'm not offering, so you know they were considered:**
> building our own modified version of Luma itself with capture baked
> in (it works, but it means replacing the file your console boots
> from and maintaining our own Luma forever — that crosses two of
> your red lines to buy what Option A already gives), and a per-game
> plugin like NTR (clean, but it can never see the HOME menu, which
> was the point).
>
> **So, the question:** **A (replace amiibo's job via SD file, capture
> starts itself, amiibo dead while installed) or B (one tap per boot,
> nothing replaced, everything else identical)?**
>
> Either answer unblocks the work the same day. No answer is also
> fine — the screen-reading tests continue in a normal app either
> way, and nothing gets built toward A or B until you pick.

---

## Appendix — sources and cross-references

- Launch mechanics, substitution semantics, dependency lifetime trap,
  PM panic trap, TID table, Wumiibo/NoAmii/Rehid/Pretendo precedents:
  `lanes/s3-launch/LAUNCH.md` §§1–6 (pinned Luma source
  `78d2a27c…`; 3dbrew NS/Title List/Process Manager corroboration).
- Capture facilities (bit-31 window, SVC 0x80 dispatch, KIP position,
  CXI exheader pass-through): `lanes/s3-rosalina/ROSALINA.md`
  Claims 1.1–4.5, §6.
- Window memcpy path, `nwm`-host precedent, register offsets:
  `lanes/s3-ntr/NTR.md` §§1–5.
- GPU-right blocking analysis, static VRAM mapping route, grant table:
  `lanes/s3-grants/GRANTS.md` §§1–6 (rows 1–3, 5 in particular).
- Safety text being priced: `DESIGN.md` §0 (esp. §0.2 items 1–5,
  §0.3, §0.4, §0.5), §4/§4.1, §6.3, §7, §10.
- DESIGN corrections owed regardless of decision (LAUNCH §6.5):
  §0.3/§0.4/§3.1's scan-and-load claim is false; §0.4's file table
  must be rewritten per the chosen shape; the module TID should be
  renamed `00040130000caa02` wherever a novel TID survives.

*End of memo. Design only — no code, no package, and no exheader
experiment was produced by this lane.*
