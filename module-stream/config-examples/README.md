# config-examples — ready-made `sdmc:/3ds-capture/config.txt` files

Copy ONE of these to the SD card as `/3ds-capture/config.txt` (the
module reads only that name). Lines starting with `#` are comments.
Every key not listed keeps its default, and with no config file at all
the module streams the synthetic test pattern exactly as before.

| File | CXI to use | What it tests |
|---|---|---|
| `00-default.txt` | either | known-safe baseline (pattern) |
| `10-fb-bit31.txt` | `3dscapture.cxi` | real screens via Luma's bit-31 window |
| `11-fb-bit31-both-screens.txt` | `3dscapture.cxi` | real screens, top + bottom |
| `12-fb-bit31-right-eye.txt` | `3dscapture.cxi` | 3D right eye on the top screen |
| `13-fb-bit31-rosalina-select.txt` | `3dscapture.cxi` | only if 12/10 tear or show the wrong buffer |
| `14-fb-bit31-snapshot.txt` | `3dscapture.cxi` | tearing A/B: half-res frames read in one burst (`fb_snapshot=on`) |
| `20-ext-fb-vram.txt` | `3dscapture-ext.cxi` | pixels through the read-only VRAM window |
| `21-ext-fb-gsp.txt` | `3dscapture-ext.cxi` | addresses from gsp::Gpu instead of registers |
| `22-ext-fb-vram-cacheflush.txt` | `3dscapture-ext.cxi` | only if 20 ghosts: flush the cached VRAM view first (`fb_cache=flush`) |
| `30-ext-sleep-pause.txt` | `3dscapture-ext.cxi` | pause while the lid is shut |
| `31-ext-encode-core1.txt` | `3dscapture-ext.cxi` | encoder on core 1 |
| `32-ext-encode-core2.txt` | `3dscapture-ext.cxi` | encoder on New 3DS core 2 |

`tools/run_all_selftests.py` checks that every key here is one the
module actually parses.
