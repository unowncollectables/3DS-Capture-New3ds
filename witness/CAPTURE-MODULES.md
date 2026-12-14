# Witness capture modules

The PC viewer side of 3DS Capture lives in the Witness app. This
folder carries its capture-specific modules, copied from the app tree
so this repository is self-contained for the streaming work:

- `wcapture.py` — the Capture tab: WCF2 receiver, tile/frame handling,
  stream controls
- `wdiscovery.py` — console discovery (last-known → unicast probe →
  manual; no broadcast dependency)
- `wfastdecode.py` — the fast JPEG decode path
- `wvideo.py` — video/screenshot helpers
- `wsession.py` — session layer over discovery: identity-gated
  persistence, bounded auto-reconnect, target pin (used by `wcapture`)
- `TAB.md` — the Capture tab's design and verification record

These modules import the rest of the Witness app (`wcore`, `wtheme`,
and friends), which is not duplicated here; run them as part of the
full app. They are included so the protocol's PC half can be read,
built, and tested alongside the console half.
