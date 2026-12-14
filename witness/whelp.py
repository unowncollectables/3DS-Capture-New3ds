"""THE WITNESS -- the Help window's words, kept as plain data.

WHY this is a separate module, and why it imports nothing: help
text changes for wording reasons far more often than the app
changes for code reasons. Keeping it as pure data -- two lists of
tuples, no Tkinter, no imports at all -- means it can be read,
checked and edited on its own, and the self-test can assert on it
headless (every section present, every state word explained)
without opening a window.

The reader is Nate, and the voice follows the rest of The Witness:
warm, plain, and honest about whose fault something is. Where the
app cannot tell, the text says so instead of dressing a guess up
as a fact. The one deliberate oddity is the literal token
{VERSION} in the About section: integration replaces it with the
real version string when the Help window is built, so the version
is stated in exactly one place in the codebase, not copied here
to go stale.
"""

# -- keyboard shortcuts ----------------------------------------------
# This list is the contract: integration wires exactly these keys,
# exactly as described here, so the Help text can promise them.
# If a shortcut ever changes, it changes here and in the wiring in
# the same breath -- a Help page that promises a dead key is worse
# than no Help page at all.
SHORTCUTS = [
    ("F5", "Refresh the SESSIONS library and the BUILDS list."),
    ("Ctrl+F", "Jump straight to the search box on the SESSIONS tab."),
    ("Ctrl+1", "Switch to the first tab."),
    ("Ctrl+2", "Switch to the second tab."),
    ("Ctrl+3", "Switch to the third tab."),
    ("Ctrl+4", "Switch to the fourth tab."),
    ("Ctrl+5", "Switch to the fifth tab."),
    ("Ctrl+6", "Switch to the sixth tab."),
    ("Esc", "Close the pop-up window you have open (Help, a digest, "
            "a timeline, and the like)."),
]


HELP_SECTIONS = [
    (
        "What The Witness does",
        "The Witness sits on your PC and listens. When you play a "
        "test build on one of your New 3DS consoles, the game sends "
        "it a running commentary over Wi-Fi -- what it is loading, "
        "where it is, how it is doing -- and The Witness saves every "
        "word of it.\n\n"
        "That matters most on the bad runs. When a game locks up, "
        "you should not have to remember what happened or describe "
        "it from memory: the record is already here, saved the "
        "moment it happened, with screenshots. You play, you glance "
        "at the state word, you tap your verdict -- and when "
        "something goes wrong, you send Ghost one file (the Ghost "
        "Packet, below) and he has everything.\n\n"
        "Leave it running before you launch a game. It starts "
        "listening on its own, it can start tucked away in the tray, "
        "and it is happy to sit there doing nothing until a console "
        "shows up. It is infrastructure, not an event.",
    ),
    (
        "The state words, in plain English",
        "Each console gets a big state word on its LIVE tab. The "
        "same colour rides on the tray icon down by the clock, so a "
        "glance at the taskbar tells you the story. Here is what "
        "each word means, and what -- if anything -- you need to "
        "do.\n\n"
        "WORKING (green) -- the game is running and its progress "
        "counters are moving. A long load counts as WORKING too, "
        "because the load counters climb while it works. What to "
        "do: nothing. Play on.\n\n"
        "LOADING (blue) -- the game is in the middle of a load, and "
        "the load itself is reporting progress. The line under the "
        "banner says what is loading and how far along it is. This "
        "is a kind of WORKING, never an alarm. What to do: nothing "
        "-- wait it out like any load.\n\n"
        "WITNESS STALE (amber) -- the game is still sending signs "
        "of life, but the detailed view The Witness normally reads "
        "has gone quiet, so the banner blames The Witness, not the "
        "game: it means \"I can't see the engine properly right "
        "now.\" What to do: nothing urgent. Keep playing; if it "
        "stays stale for a long while, mention it when you send "
        "the packet.\n\n"
        "CRASHED (red) -- the console is still sending, but every "
        "counter in the game has frozen: the game itself has "
        "stopped. The banner names the spot it froze on. What to "
        "do: tap your verdict (Locked up or Crashed, whichever "
        "fits what you saw), then make a Ghost Packet and send it "
        "-- that zip is the whole story of the crash.\n\n"
        "DISCONNECTED (grey) -- the stream has stopped entirely. "
        "Usually that just means the console is off, the game was "
        "closed, or you walked out of Wi-Fi reach. The banner shows "
        "\"last seen\" -- when the last message arrived -- so you "
        "can tell a just-now ending from an old one. What to do: "
        "nothing, if you finished playing. If the game is still "
        "running in front of you and it says DISCONNECTED, see "
        "\"If a console doesn't show up\" below.",
    ),
    (
        "What's happening (the plain-English panel)",
        "Under the state banner on every LIVE tab sits the What's "
        "happening panel: one live sentence in plain English -- "
        "\"Loading level 2, 78%\", \"Playing, running fine\", "
        "\"Frozen -- the engine stopped answering\" -- and a short "
        "feed of recent events underneath it, in the same plain "
        "words: loads starting and finishing (and how long they "
        "took), problems caught, memory warnings, stalls.\n\n"
        "It is a translation of the same stream the raw feed shows "
        "in the console's own technical lines. Lines The Witness "
        "does not know how to translate are left out of the panel "
        "-- they are never guessed at -- and nothing is lost: the "
        "raw version is one tick away with the Feed toggle beside "
        "the panel.\n\n"
        "Two toggles sit next to it. \"What's happening\" hides or "
        "shows this panel, and \"Feed\" hides or shows the raw "
        "feed. Hide both if you want a calm window; the capture "
        "keeps saving everything either way.",
    ),
    (
        "Your verdict buttons",
        "On every LIVE tab -- and again in the SESSIONS library -- "
        "there are three buttons: Works, Locked up, and Crashed, "
        "plus a line for a short note. That is your verdict, and it "
        "matters because your eyes are the ground truth: the app "
        "can only infer what happened from the stream, but you were "
        "holding the console.\n\n"
        "Tap the one that fits while the run is still fresh in your "
        "mind, and add a note if there is anything worth saying -- "
        "what you were doing, where you were in the game, anything "
        "odd you noticed. \"Froze walking through the second door\" "
        "is gold.\n\n"
        "Your verdict and note are saved beside the capture and "
        "ride into every summary, digest and Ghost Packet for that "
        "run, so Ghost sees your call alongside the machine's -- "
        "and when the two disagree, yours wins.",
    ),
    (
        "Ghost Packets \u2014 the one zip to send",
        "After a test -- especially a bad one -- click Ghost "
        "Packet. The Witness makes one zip file named for the game, "
        "build and date, containing the full capture, the digest, "
        "the summary, your verdict and note, and the session's "
        "screenshots and any recording.\n\n"
        "That one zip is the whole evidence bundle. You do not need "
        "to find the log file, or the screenshots folder, or "
        "remember which run it was: send Ghost that zip in chat and "
        "he has everything, matched up correctly.\n\n"
        "You can make a packet from the LIVE tab while a run is "
        "still going, or later from SESSIONS or BUILDS -- it is "
        "built from the saved capture, so it always says what the "
        "capture says.",
    ),
    (
        "Screenshots and live view",
        "Games send screenshots as they play. Each one appears on "
        "the LIVE tab and is saved as a picture file, and recent "
        "ones line up in the filmstrip under the main picture. "
        "Click any picture in the filmstrip to save a copy "
        "somewhere else.\n\n"
        "The frame on screen when a crash hits is special: it gets "
        "pinned, with a red border in the filmstrip, and it is never "
        "overwritten by later frames. It is the visual evidence of "
        "the freeze, so it is kept no matter what.\n\n"
        "The View buttons -- Stills, Live, Off -- choose what the "
        "console sends. Stills is a picture every few seconds (and a "
        "full one at a stall). Live asks for a moving view of the "
        "top screen, about five pictures a second, on builds that "
        "carry the live sender; if the Wi-Fi drops a piece, the "
        "picture is marked PARTIAL and repairs itself a moment "
        "later instead of dying. Off turns pictures off while the "
        "log lines keep flowing.\n\n"
        "While Live is on, the Record button saves every picture "
        "shown into the session's folder. Reopen that session from "
        "SESSIONS and choose Watch recording to play the run's "
        "pictures back at the pace they arrived -- the moment a bug "
        "happened, on your PC, no phone camera pointed at a console "
        "required. Recordings ride the Ghost Packet like every "
        "other frame.",
    ),
    (
        "Sessions and Builds \u2014 the library",
        "SESSIONS is every capture in the captures folder, listed "
        "with its date, game, build, length, outcome and your "
        "verdict. The search box at the top filters by those "
        "details -- game, build, date, verdict. The Search lines "
        "button does something different and very handy: it searches "
        "inside the captures themselves, every line the console "
        "sent, so you can find a place name or a state word and jump "
        "straight to the session it happened in.\n\n"
        "Open a session (the Open timeline button, or just "
        "double-click it) to see its timeline: a graph of the run "
        "you can scrub along, with stalls, lost-message gaps and "
        "the lines leading into each stall. From there you can read "
        "its digest, copy its summary, watch its recording, or make "
        "its Ghost Packet.\n\n"
        "Select exactly two sessions and click Compare two "
        "sessions, and their timelines overlay, stalls marked, with "
        "a one-line answer to the question that matters: did it "
        "stall at the same place?\n\n"
        "BUILDS is the same history arranged the other way: per "
        "game, per build, every run with its outcome, length and "
        "your verdict -- the programme's testing memory. It answers "
        "\"how did this build do across all its runs?\" at a "
        "glance, and two runs selected there can be compared the "
        "same way.",
    ),
    (
        "Keyboard shortcuts",
        "A short set, wired to do exactly what is written here:\n\n"
        "F5 -- refresh the SESSIONS library and the BUILDS list, "
        "for when a new capture has landed and the list has not "
        "caught up.\n\n"
        "Ctrl+F -- jump straight to the search box on the SESSIONS "
        "tab, ready to type.\n\n"
        "Ctrl+1 to Ctrl+6 -- switch tabs: Ctrl+1 for the first tab, "
        "Ctrl+2 for the second, and so on up to Ctrl+6.\n\n"
        "Esc -- close the pop-up window you have open: this Help "
        "window, a digest, a timeline, and windows like them.",
    ),
    (
        "If a console doesn't show up",
        "A console appears on its own, usually within seconds of "
        "the game starting. If one does not, work through these in "
        "order -- one of them is almost always it:\n\n"
        "Same Wi-Fi. The console and this PC must be on the same "
        "network. A guest network, or the PC on a cable while the "
        "console is on a different Wi-Fi name, will keep them "
        "strangers.\n\n"
        "The game build must be running. Only test builds that "
        "carry The Witness sender can stream -- the game has to "
        "actually be launched, not just installed.\n\n"
        "The Witness must be listening. The header should say "
        "\"Listening on UDP 39731 -- launch the game now.\" If it "
        "says Stopped, click Start.\n\n"
        "Give the beacon a moment. While listening, The Witness "
        "calls out \"I am here\" every couple of seconds, and "
        "consoles answer that call and aim at it automatically -- "
        "there is no address to type in, ever. If the call is being "
        "blocked (some routers keep Wi-Fi devices from seeing each "
        "other; it is sometimes called AP or client isolation), "
        "the console will never hear it, and that router setting is "
        "the fix.\n\n"
        "Still nothing? Note the time and what the game was doing, "
        "and tell Ghost -- the header's listening line and whether "
        "other consoles show up are the two facts that narrow it "
        "down fastest.",
    ),
    (
        "Settings in plain words",
        "Everything in the header, in the order you meet it:\n\n"
        "UDP port (39731) -- the door number consoles knock on. "
        "Leave it alone unless a build says otherwise; if you "
        "change it, click Stop, then Start, so the change takes "
        "effect, and your setting is remembered.\n\n"
        "Start / Stop -- starts or stops listening. Listening is "
        "the normal state; stop only if you need the port free.\n\n"
        "Captures folder -- where captures, screenshots, digests "
        "and Ghost Packets are saved. It defaults to beside the "
        "app. If the disk-space warning appears (it shows under "
        "250 MB free, and louder under 50 MB), free some space or "
        "point this somewhere roomier before the next run -- it is "
        "there so a capture never fails mid-run.\n\n"
        "Sound cues -- the short sounds for a crash, a disconnect "
        "and a recovery. Beep on crash and Flash on crash are the "
        "two halves of the crash alert: the beep and the window "
        "flashing and raising itself, so a crash reaches you from "
        "across the room. Untick any of them for a quieter desk; "
        "the banner and the tray colour still tell the story.\n\n"
        "Tray icon and start minimized -- the tray icon, down by "
        "the Windows clock, carries the state colour (green working, "
        "red crashed, grey disconnected). Start minimized opens The "
        "Witness tucked into the tray instead of as a window; it is "
        "listening either way.\n\n"
        "Feed and What's happening (on each LIVE tab) -- show or "
        "hide the raw feed and the plain-English panel. Purely "
        "about what you look at: the capture saves everything "
        "regardless.",
    ),
    (
        "3DS CAPTURE -- seeing your 3DS on the PC",
        "The 3DS CAPTURE tab shows what is on your New 3DS's two "
        "screens, live, right here -- there is no separate viewer "
        "to run.\n\n"
        "To use it: start the 3DS Capture module on the console "
        "(Homebrew Launcher, then 3dscapture-launcher), then click "
        "Find my 3DS. If your Wi-Fi hides it, type the address the "
        "launcher shows into the box and click Connect. After the "
        "first picture arrives the address is remembered.\n\n"
        "Under the pictures: frames per second for each screen, how "
        "much Wi-Fi it is using (kbps), and how many frames were "
        "dropped. A few drops are normal; lots of them means the "
        "Wi-Fi is struggling.\n\n"
        "Screenshot saves both screens as PNG pictures. Record "
        "writes each screen to a video file (.avi) until you press "
        "it again. Open recordings folder shows you where they go. "
        "Stop / Disconnect lets go of the console.\n\n"
        "Load capture.log reads the log file the 3DS module writes "
        "on its SD card (3ds-capture/capture.log) and explains in "
        "plain words what happened: whether it started, whether "
        "real screen capture worked, how hard it worked the CPU, "
        "and whether frames were dropped. Send that file to Ghost "
        "if something looks wrong.\n\n"
        "Share with OBS serves the pictures on this PC only, so OBS "
        "can show them as a Browser Source "
        "(http://127.0.0.1:8090/obs/top).",
    ),
    (
        "About The Witness",
        "The Witness {VERSION} -- the live log receiver for Nate's "
        "New 3DS ports: Serious Sam, Star Wars Jedi Knight, and Jak "
        "and Daxter.\n\n"
        "It is named after the Witness in Destiny -- the thing that "
        "watches everything and misses nothing -- and it is built "
        "to live up to that: tiny, quiet, and never in the way of "
        "the games it watches. It is made with the Python standard "
        "library only, so there is nothing extra to install and "
        "nothing extra to break.\n\n"
        "Built by Ghost, for Nate -- so a hang on a console across "
        "the room becomes a zip file in chat, with the whole story "
        "already inside it.",
    ),
]
