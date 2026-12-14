# PACKAGE-5.md — Test Package #5 Record (probe2 path battery, app vehicle)

**Status: BUILT + verifier-gated. NOT run on any console.**
Date: 2026-12-11. Package home: `~/workspace/3ds-capture/test-package-5/`
Card: `TEST-CARD-05.md` (15 numbered steps).

## Relationship (the line that matters)

**Package #5 supersedes Package #4 as the current hardware ask.**
Packages #3 and #4 remain **DO-NOT-RUN** — their novel-TID CXI shape can
never launch under stock Luma3DS (`lanes/s3-launch/LAUNCH.md`) — and are
untouched by this package. Package #5 is deliberately the **app vehicle
only**: the §0-audited probe2 `.3dsx` under the Homebrew Launcher. No
sysmodule is in this package; the probe2 CXI vehicles exist and are
audited (`lanes/s3-audit3/AUDIT-4.md`, CLEAN-WITH-NOTES) but await
Nate's launch-vehicle decision and are **not** shipped here.

## Contents and hashes (SHA-256)

| File | Size | SHA-256 |
|---|---|---|
| `test-package-5-sd.zip` (the package) | 54,133 B | `97907bdf1dd4fbce9d991d883f3200dbde36846056adb3c32f06adb76a493220` |
| `sd/3ds/probe2/probe2.3dsx` | 111,288 B | `af409f8883d2d9a06c20e0e25ac76287ab34f43dd7dce63ba0f48a3a785d5642` |
| `sd/3ds-capture/config.txt` | — | `ca107570dd10995071ec6082566927740fc823ef581680e33506848938a24fef` |
| `sd/PLACEMENT.txt` | — | `43ddae479949a79502efbaa9a7f8523da7a4beb5d2cd3fcb6669b0e8e2a326f7` |
| `sd/REMOVAL.txt` | — | `98e5c002edea3afbcfe254d9d97feb8232084d21d2635017c2e6e074805fa8a1` |
| `TEST-CARD-05.md` | — | `1abf01bcce9631772d0bdadffcc6ddeddd1fb57ae0a1e5ecef1b2117ee0e6786` |

Source artifact: `lanes/s3-probe2/probe2.3dsx` — identical hash
(`af409f88…`, matches PROBE2-IMPL.md §1 and AUDIT-4.md §0). The `.3dsx`
**inside the zip** was extracted and hash-compared against the lane
artifact: **MATCH**.

## SD layout (complete — DESIGN.md §0.4 discipline, app-vehicle form)

Placed by the zip (exactly these, per `sd/PLACEMENT.txt`):

- `/3ds/probe2/probe2.3dsx` — standard Homebrew Launcher location.
- `/3ds-capture/config.txt` — the battery's config: the established
  defaults (`port=39733`, `fps_cap=30`, `jpeg_quality=75`,
  `screens=top`, `log=on`, `discovery=on`) plus `probe_paths=all`
  (the key confirmed from PROBE2-IMPL.md §2 / `main.c`
  `parse_probe_paths`: absent/empty/`all` = every step V1–V9 runs;
  V0 always runs).

Plus the bookkeeping files `/PLACEMENT.txt` and `/REMOVAL.txt` at the
card root (package metadata, not payload).

Runtime extras declared in `REMOVAL.txt` (via `# extra-allowed:`):

- `/3ds-capture/app-probe.log` — created at runtime by the app; the
  only log this package creates.

**`capture.log` is NOT created by this package and is NOT listed** —
that filename belongs to the CXI vehicles, which are not here.

Removal = the REMOVAL.txt delete list, nothing else exists
(card step 15). Nothing is installed; nothing boots with the console;
the app runs only when launched from the Homebrew Launcher and exits
back to it when the battery completes (PROBE2-IMPL.md §2: the app
vehicle returns from `main`; only the CXI vehicle parks).

## Gates (all run 2026-12-11, on the final files)

| Gate | Target | Result |
|---|---|---|
| `lanes/verifier/verify_package2.py` | `test-package-5/sd/` | **PASS — zero violations, zero warnings** |
| `lanes/verifier/verify_package2.py` | `test-package-5/test-package-5-sd.zip` | **PASS — zero violations, zero warnings** |
| `tools/verify_package.py` (v1 cross-check) | `sd/` and the zip | **PASS** (both) |
| Zip `.3dsx` hash vs `lanes/s3-probe2/probe2.3dsx` | — | **MATCH** (`af409f88…`) |
| §0 audit gate | probe2 artifacts | AUDIT-4.md signed **CLEAN-WITH-NOTES** (notes N1–N3 are standing/disclosed properties, non-blocking); the `.3dsx` is CLEAN-WITH-NOTES (N1, N2, N3) |

## Triage readiness (companion deliverables, in `lanes/s2-triage/`)

- `PROBE2-TRIAGE-ADDENDUM.md` — the per-PATH branch table (all seven
  paths × WORKS/DENIED/FAULTED/SKIPPED → proves / next, incl. the
  combined-outcome readings) for the probe-2 dialect.
- `lanes/s2-hwcards/parse_capture_log.py` — extended with PATH /
  PROBE2 parsing and `path_triage()`; selftest **34/34 PASS**
  (SHA-256 `e40410a01b367a8dc18a993c4c7425d4e6622605aa084de67befbe11bf295ac6`).
- `generate_probe2_logs.py` + `probe2-logs/` + `probe2-outputs/` —
  dry run over the five main branches (all-work, bit31-only,
  static-only, all-denied, backdoor-fault-truncated): **all five
  triage correctly, 0 unparsed lines each** (base branches O3 / O4 /
  O4 / O1 / O8 respectively).

## Hardware ask (what Nate does)

Dev unit (Mario-edition) only — the red XL is excluded by name, in
bold, on the card. One HBL run of `probe2`; send back
`sdmc:/3ds-capture/app-probe.log` whole.
