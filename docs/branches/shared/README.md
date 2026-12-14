# shared/ — capture code used by more than one branch

- `capture_real.inc` — the real-capture implementation behind
  `capture.h` (register discovery, sanity, de-rotation, format
  conversion, full + half-res slices). Included by
  `bit31-window/tree/source/capture_bit31.c` (WINDOW_BIT31) and
  `static-window/tree/source/capture_static.c` (WINDOW_STATIC);
  identical copies live in both trees (the trees are self-contained
  so a branch can be built without this folder).
- `host_test_capture.c` — host proof of the conversion half.
  Build & run (from this folder):
  `cc -DCAPTURE_HOST_TEST -I. host_test_capture.c -o /tmp/host_test_capture && /tmp/host_test_capture`
  Result 2026-12-13: **HOSTTEST ALL PASS** (top/bottom × RGB565,
  top × RGB8; stored layout encoded independently in the test).
- `capture.h` — a byte-identical copy of
  `module-stream/source/capture.h`, present only so the host test
  compiles from this folder. The trees carry their own originals.
