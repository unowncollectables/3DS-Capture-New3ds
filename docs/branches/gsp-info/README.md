# gsp-info branch — pointer

Activation lines, sub-branches (B3a no-action / B3b execute), the
grant-decision gate, and the cold-executable build steps are all in
**BRIEF.md** in this folder. Pre-built here: `capture_gspinfo.c`
(compile-checked discovery scaffold). No CXI is pre-built, by
design — the variant needs a `gsp::Gpu` exheader grant the streamer
does not have, and grant changes are Nate's decision (BRIEF §1).
