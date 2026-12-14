# BRANCH: backdoor-only — the kernel backdoor is the only pixel path that works

**Status: BRIEF-ONLY. No artifact pre-built, and none will be —
this branch's correct output is a decision packet, not a build.**
Cold-executable: the packet in §3 can be assembled by a fresh lane
from this brief alone.

## Activation — the exact log lines

From Test Package #5's `app-probe.log`, the combination:

```
3DSCAP PATH name=backdoor result=WORKS reason=kernel-copy-nonzero
```
with `bit31-pixels`, `static-window`, and `gx-transfer` all
not-WORKS, and (usually) `PROBE VERDICT … outcome=O1|O5` /
`fb_access=direct` (the verdict mapping counts the backdoor as a
direct read — read the PATH lines, not just the outcome).

Corroboration sub-case: backdoor WORKS **and** bit31-pixels WORKS
with `3DSCAP PROBE2 backdoor … match_window64=yes` — that is NOT
this branch; the window stays primary (triage addendum §3) and the
bit31-window pre-build activates. This brief does not execute.

## 1. Why no streamer variant exists for this branch — by design

- The backdoor is **app-vehicle only, by construction**: probe2's
  CXI builds garbage-collect `svcCustomBackdoor` out entirely and
  log the step SKIPPED `cxi-vehicle-not-attempted` (AUDIT-4 §3,
  verified in the binaries). There is no CXI backdoor build to
  activate, and making one would mean deliberately adding SVC
  0x80 to a sysmodule — a kernel-extension dependency (Luma k11)
  as the *product's* capture mechanism.
- Triage addendum §2, backdoor WORKS row: "A last-resort path
  exists in the app vehicle. **App-only by design — it never
  becomes the CXI plan.**"
- §0 posture: the backdoor itself is not a §0 violation (read-only
  kernel copy into the caller's own buffer, SD-only file access),
  but a *product* built on it inherits the app shape's limits: no
  autostart-equivalent, no HOME-before-launch capture, per-title
  existence — the exact weaknesses DESIGN §1.4/§7 reject for the
  NTR shape. That trade is Nate's to make with eyes open, not a
  lane's to pre-build around.

## 2. What this outcome proves

`svcCustomBackdoor` (SVC 0x80) is serviced on Nate's dev-unit Luma
setup (k11 extension active) and the kernel-side copy returns live
framebuffer bytes at the V2-derived address — which also means V2's
address was right even if every user-mode window read failed. The
window *mapping* is what is closed to this vehicle, not the
address, not the framebuffer.

## 3. The decision packet (assemble, do not send without Nate)

Contents, in order:
1. The five PATH lines + the backdoor result line, verbatim.
2. §2 above, in plain words: "the address is known-good; only the
   user-mode windows are closed in the app vehicle."
3. The three options, with the lane's recommendation marked:
   - **(i) RECOMMENDED — CXI-vehicle probe run first.** The app
     vehicle's window mappings are the *widest-grant* case for
     windows but the sysmodule's mapping surface differs (static
     mapping is an exheader request the app cannot make). Run
     probe2-baseline + probe2-mapping CXIs under the Option B
     launch shape (after the re-TID build, BRANCH-MAP.md
     §Vehicle) before concluding any window is closed to the
     product shape. Cost: one more dev-unit session.
   - **(ii) App-shaped capture product.** Accept an HBL-launched
     capture app (per-title existence, no HOME capture before
     launch) built on the backdoor read. This re-opens DESIGN
     §3.1's shape decision — Nate's call, recorded as a DESIGN
     amendment if taken.
   - **(iii) Stop Phase 1.** Record "no §0-compatible capture path
     in the product shape" and close the capture-path question
     until a new mechanism appears. The streaming module, viewer,
     discovery and protocol work all remain valid and shipped-shape
     (synthetic capture) — nothing is wasted.
4. What each option costs / risks, one line each, no advocacy
   beyond the marked recommendation.

## 4. Gates

No build, no package, no config ships from this branch. The only
lane action on activation is assembling §3's packet into the
session record for Nate.
