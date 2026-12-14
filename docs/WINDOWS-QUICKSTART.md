# Windows quick start: Witness + 3DS Capture

One page, start to finish. **No PowerShell, no commands.**

## 1. Install Python (once)

1. Download Python 3.12 or newer from https://www.python.org/downloads/windows/
   (the normal "Windows installer (64-bit)").
2. In the installer, tick **"Add python.exe to PATH"**, then **Install Now**.
   (Tk, the window toolkit Witness uses, is included.)

## 2. Get the project (once)

Download the repo as a zip from GitHub (green **Code** button -> **Download
ZIP**) and unzip it somewhere you'll keep it, or clone it if you already use
Git. Keep the folder where it is; the shortcut points into it.

## 3. Set up Witness (once)

Double-click **`witness\INSTALL-CAPTURE.bat`**.

It makes the Python environment, installs the one dependency (Pillow) and
puts a **Witness (3DS Capture)** icon on your Desktop. That's the only setup.

## 4. Use it

1. On the 3DS: Homebrew Launcher -> `3dscapture-launcher` -> start the module.
   Note the IP it shows.
2. On the PC: double-click **Witness (3DS Capture)**, open the **3DS CAPTURE**
   tab (or press Ctrl+4) and click **Find my 3DS**. If it can't find the
   console, type the IP into the box and click **Connect**. The first time,
   Windows asks if Python may use the network: allow **Private networks**.
3. You'll see both screens live. Under them:

| Button | Does |
|---|---|
| Screenshot | saves a PNG of each screen |
| Record | starts / stops recording: one `.avi` per screen (plays in VLC, Movies & TV, editors) |
| Stop / Disconnect | lets go of the console |
| Open recordings folder | opens the folder screenshots and recordings go to |
| Load capture.log... | reads the `capture.log` from the SD card and explains it in plain English |
| Size | auto / 1x / 2x |
| Share with OBS | see below |

The IP is remembered after the first picture arrives. Tick **Look for the 3DS
when Witness opens** in the SETTINGS tab if you want it to connect by itself.
The same Witness window still does everything it always did (LIVE, SESSIONS,
BUILDS...).

## 5. Streaming into OBS

Tick **Share with OBS** on the 3DS CAPTURE tab, then in OBS: Sources -> + ->
**Browser** -> URL `http://127.0.0.1:8090/obs/top`, width 400, height 240 (add
a second one with `/obs/bottom`, 320 x 240). Resize in OBS as you like.
`http://127.0.0.1:8090/` in any browser shows both screens. The feed only
listens on this PC.

## 6. If something is wrong

- "Looking for your 3DS..." never ends: wrong network (PC and 3DS must be on
  the same Wi-Fi), module not started, or Windows Firewall blocked Python
  (Windows Security -> Firewall -> Allow an app). Type the IP and Connect.
- Banner says **Picture stopped**: the 3DS lid is shut with `sleep_pause=on`,
  or the Wi-Fi dropped.
- You see moving colour bars instead of the game: that is the test pattern
  (the default, or real capture fell back). See `3ds-capture/TESTING.txt`
  on the SD card, then click **Load capture.log...** and send me what it says
  (or the file itself).
- The tab shows "could not start": send the text shown there.

## Advanced: the old stand-alone viewer

Still there if you want it (command line; same Pillow venv):

    .venv\Scripts\python spike2-full\pc_viewer.py 192.168.1.50

Keys: h help, s screenshots, r record, l layout, o clean mode, q quit. Options
(`--help` lists all): `--scale`, `--layout side`, `--record`, `--http`
(OBS), `--obs` (window capture). Run with no IP from a shortcut and it asks
for the IP in a pop-up.

## Manual install (if you prefer commands)

    git clone https://github.com/unowncollectables/3DS-Capture-New3ds.git
    cd 3DS-Capture-New3ds
    python -m venv .venv
    .venv\Scripts\pip install -r requirements.txt
    .venv\Scripts\pythonw witness\witness.pyw

Self-test: `.venv\Scripts\python witness\witness.py --selftest`.
