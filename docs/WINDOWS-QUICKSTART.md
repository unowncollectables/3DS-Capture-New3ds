# Windows quick start: the PC viewer

One page, start to finish. Everything here runs on your Windows PC;
nothing needs admin rights except the Python installer.

## 1. Install Python (once)

1. Download Python 3.12 or newer from https://www.python.org/downloads/windows/
   (the normal "Windows installer (64-bit)").
2. In the installer, tick **"Add python.exe to PATH"**, then
   **Install Now**. Tk (the window toolkit the viewer uses) is included.
3. Open a new **PowerShell** window and check: `python --version`.

## 2. Get the project and its one dependency (once)

In PowerShell, in the folder where you keep the repo:

    git clone https://github.com/unowncollectables/3DS-Capture-New3ds.git
    cd 3DS-Capture-New3ds
    python -m venv .venv
    .venv\Scripts\activate
    pip install -r requirements.txt

(If PowerShell refuses to run activate, run once:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.)
The only dependency is Pillow. Check everything works without a console:

    python spike2-full\pc_viewer.py --selftest

It should end with a line starting `PASS selftest`.

## 3. Run the viewer

Every time: open PowerShell in the repo folder, then

    .venv\Scripts\activate
    python spike2-full\pc_viewer.py 192.168.1.50

using your console's IP (shown by the launcher, or in your router's
device list). The console and PC must be on the same Wi-Fi/network.
The first time Windows asks whether Python may use the network: allow
**Private networks**.

After the first run the IP is remembered, so next time just:

    python spike2-full\pc_viewer.py

The layout (stacked / side by side), zoom and window position are
remembered too (in `%APPDATA%\3dscapture\viewer.json`;
`--forget` clears it).

## 4. Keys in the viewer window

| Key | Does |
|---|---|
| h | show / hide the key list |
| s | save a PNG screenshot of each screen (in the current folder) |
| r | start / stop recording: one `.avi` per screen (plays in VLC, Movies & TV, editors) |
| l | stacked <-> side by side |
| o | clean mode: hide the status lines (for window capture) |
| q / Esc | quit |

Useful options (`--help` lists all): `--scale 1|2|3` zoom,
`--layout side`, `--record` (start recording at once),
`--record-dir D:\captures`, `--record-fps 30`.

## 5. Streaming into OBS

Two ways; pick one.

**A. Browser Source (recommended).** Start the viewer with a local web
server:

    python spike2-full\pc_viewer.py --http

In OBS: Sources -> + -> **Browser** -> URL
`http://127.0.0.1:8090/obs/top`, width 400, height 240 (add a second one
with `/obs/bottom`, 320 x 240). Resize/scale the sources in OBS as you
like. `http://127.0.0.1:8090/` in any browser shows both screens and the
links. Add `--no-window` to run without the viewer window at all (Ctrl+C
stops). The server only listens on this PC unless you add
`--http-bind 0.0.0.0`.

**B. Window Capture.** Start `python spike2-full\pc_viewer.py --obs`
(fixed size, black background, no status lines; add `--borderless`
to drop the title bar, then q / Esc closes it). In OBS add a **Window
Capture** of "3DS Capture viewer".

## 6. If something is wrong

- "could not connect": wrong IP, console not streaming yet, or the PC
  firewall blocked Python (Windows Security -> Firewall -> Allow an app).
- Status line says "no frames for N s": the lid is shut with
  `sleep_pause=on`, or Wi-Fi dropped.
- You see the moving colour bars instead of the game: that is the test
  pattern (the default, or real capture fell back). See
  `3ds-capture/TESTING.txt` on the SD card and send the
  `3ds-capture/capture.log`.
