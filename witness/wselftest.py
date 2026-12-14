"""THE WITNESS -- headless selftest for the v3 app.

Feeds synthetic v1 lines through the real core: healthy flow, a
LOAD (frame loop parked at one waypoint for minutes, dwell huge,
but the staged/upload counters climbing -- must read WORKING,
never CRASHED), a full freeze (packets arriving, every engine
counter identical -- must read CRASHED after the freeze window),
silence after the freeze (DISCONNECTED, last seen crashed),
recovery, a deliberately gapped sample stream (the console's
net= counters skip), and v2 screenshot frames; then writes fake
captures to a temp folder and verifies the session library
(indexing, outcome, episodes, ring attachment, gap recomputation)
and the settings roundtrip; then the W31LIVE heartbeat (Sam
B33): tolerant parsing, LOADING / CRASHED / STALE discrimination
on the live core, and library episodes reclassified as load time
by heartbeat evidence. Prints PASS/FAIL per check and a final
verdict; exit code 0 only if everything passed.

No Tkinter is imported by anything this module touches.
"""

import glob
import os
import socket
import struct
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import wcore
import wsessions
import wsettings


def _wait_until(cond, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def run_selftest():
    results = []

    def check(name, ok, detail=""):
        results.append((name, bool(ok)))
        print("%s %s%s" % ("PASS" if ok else "FAIL", name,
                           (" -- " + detail) if detail else ""))

    # ---------------------------------------------------------------
    # Part 1: the live core -- v1 flow, park, gaps, v2 frames.
    # ---------------------------------------------------------------
    outdir = tempfile.mkdtemp(prefix="witness3-selftest-")
    core = wcore.WitnessCore(outdir=outdir, port=0, frame_timeout=0.4)
    core.start()
    dest = ("127.0.0.1", core.port)
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    direct = []

    def send_bytes(data):
        if not direct:
            try:
                tx.sendto(data, dest)
                return
            except OSError:
                direct.append(True)
                print("note: UDP send blocked in this environment; "
                      "feeding the same datagrams straight into the "
                      "core's receive path instead")
        core.handle_datagram(data, time.monotonic())

    def send(line):
        send_bytes(line.encode("utf-8"))

    sent = [0]    # simulated console datagram counter
    ctr = [100, 5000, 123456, 4]   # engframes, draws, staged, gxsub

    def w31(engdwell, engwp="FRAME_BEGIN(1)", seq=1, skip_sends=0,
            move="all"):
        # every emitted line is one datagram; skip_sends simulates
        # datagrams the console sent but the receiver never saw.
        # move="all":    every engine counter climbs (normal play)
        # move="staged": only staged/gxsub climb (a load: the frame
        #                loop is quiet and dwell is huge, but the
        #                engine is working)
        # move="none":   frozen solid (a crash: the sampler keeps
        #                reporting an unmoving snapshot)
        sent[0] += 1 + skip_sends
        if move == "all":
            ctr[0] += 3
            ctr[1] += 900
            ctr[2] += 4096
            ctr[3] += 1
        elif move == "staged":
            ctr[2] += 8192
            ctr[3] += 1
        return ("SAM/31 W31 t=%d seq=%d wp=%s dwell=%d engwp=%s "
                "engdwell=%d engframes=%d frames=101 draws=%d "
                "staged=%d gxsub=%d ringoff=0 cmdbuf=200 trace=0 "
                "gxq=2/32 net=%d/0"
                % (100000 + seq * 250, seq, engwp, engdwell, engwp,
                   engdwell, ctr[0], ctr[1], ctr[2], ctr[3], sent[0]))

    def plain(line):
        sent[0] += 1
        return line

    try:
        send(plain("SAM/31 W31HEAD file=sdmc:/sam3ds/build31-witness.log "
                   "core=2 t=99000 build=Serious Sam 3DS Build 31"))
        seq = [3]

        def nxt():
            seq[0] += 1
            return seq[0]

        send(w31(16, seq=nxt()))
        send(w31(20, seq=nxt()))
        ok = _wait_until(lambda: "SAM/31" in core.tags
                         and core.tags["SAM/31"].lines >= 3)
        check("v1 lines received + filed", ok)
        st = core.tags.get("SAM/31")
        check("flowing samples read WORKING",
              st is not None and st.base_state == wcore.WORKING
              and st.display_state(time.monotonic()) == wcore.WORKING)

        # (a) LOAD simulation: dwell is enormous and the frame loop
        # never cycles (engframes/draws flat), but the staged/upload
        # counters climb for longer than the freeze window. This is
        # a healthy 7-minute load's shape -- it must stay WORKING.
        load_end = time.monotonic() + wcore.FREEZE_WINDOW_S + 0.6
        while time.monotonic() < load_end:
            send(w31(240000, seq=nxt(), move="staged"))
            time.sleep(0.25)
        check("load (dwell huge, staged climbing) stays WORKING",
              st.base_state == wcore.WORKING
              and st.display_state(time.monotonic()) == wcore.WORKING,
              "state=%s" % st.base_state)
        load_evs = []
        while not core.events.empty():
            load_evs.append(core.events.get())
        check("no crash signalled during flow or load",
              not any(e[0] == "crashed" for e in load_evs))

        # (b) FULL FREEZE: packets keep arriving, every engine
        # counter identical. WORKING inside the grace window,
        # CRASHED once the freeze has held FREEZE_WINDOW_S.
        freeze_t0 = time.monotonic()
        early_ok = []
        crashed = False
        while time.monotonic() - freeze_t0 < 8.0:
            send(w31(30000, engwp="SWAP_RET(5)", seq=nxt(),
                     move="none"))
            if (not early_ok
                    and time.monotonic() - freeze_t0 > 1.0):
                early_ok.append(st.base_state == wcore.WORKING)
            if st.base_state == wcore.CRASHED:
                crashed = True
                break
            time.sleep(0.2)
        check("brief counter plateau still reads WORKING",
              bool(early_ok and early_ok[0]))
        check("full freeze reads CRASHED", crashed,
              "state=%s" % st.base_state)
        check("crash waypoint named from the frozen snapshot",
              st.crash_waypoint == "SWAP_RET",
              "waypoint=%s" % st.crash_waypoint)
        evs = []
        while not core.events.empty():
            evs.append(core.events.get())
        check("crashed event emitted exactly once, for the alert hook",
              sum(1 for e in evs
                  if e[0] == "crashed" and e[1] == "SAM/31") == 1,
              "events=%s" % ([e[0] for e in evs],))

        # (c) FREEZE, THEN SILENCE: the console dies / is switched
        # off mid-crash. Under the disconnect threshold the banner
        # still says CRASHED; past it the tag stands down to
        # DISCONNECTED and remembers what it last saw.
        check("crashed tag holds CRASHED under the silence threshold",
              st.display_state(st.last_rx + 4.0) == wcore.CRASHED)
        check("silence after a crash stands down to DISCONNECTED",
              st.display_state(st.last_rx + 9.0)
              == wcore.DISCONNECTED)
        check("disconnect note names the last-seen crash",
              st.disconnect_note() == "last seen CRASHED @ SWAP_RET",
              "note=%s" % st.disconnect_note())

        # recovery: one progressing sample clears the crash at once
        send(w31(20, seq=nxt()))
        check("state recovers to WORKING after the freeze",
              _wait_until(lambda: st.base_state == wcore.WORKING
                          and st.crash_waypoint is None))

        # gap: console sends 4 datagrams we never see before seq=7
        send(w31(20, seq=nxt(), skip_sends=4))
        ok = _wait_until(lambda: st.lost_packets >= 4)
        check("gap accounting counts lost datagrams exactly", ok,
              "lost=%d gaps=%d" % (st.lost_packets, st.gap_events))
        evs = []
        while not core.events.empty():
            evs.append(core.events.get())
        check("gap event emitted for the feed marker",
              any(e[0] == "gap" and e[2] == 4 for e in evs),
              "events=%s" % (evs,))

        # stand-down + fresh stream: a clean W31END goodbye reads
        # DISCONNECTED at once (last seen WORKING -- this session
        # recovered), and a new session's HEAD clears the slate
        # immediately: WORKING, crash history forgotten.
        send(plain("SAM/31 W31END t=200000 seq=999 net=%d/0"
                   % (sent[0] + 1)))
        check("clean goodbye reads DISCONNECTED at once",
              _wait_until(lambda: st.display_state(time.monotonic())
                          == wcore.DISCONNECTED))
        check("disconnect note after a recovered session",
              st.disconnect_note() == "last seen WORKING",
              "note=%s" % st.disconnect_note())
        send(plain("SAM/31 W31HEAD file=sdmc:/sam3ds/build31-witness.log "
                   "core=2 t=99000 build=Serious Sam 3DS Build 31"))
        check("fresh stream clears to WORKING immediately",
              _wait_until(lambda: st.base_state == wcore.WORKING
                          and st.display_state(time.monotonic())
                          == wcore.WORKING
                          and not st.ever_crashed))

        send(plain("JK/17 W31HEAD file=sdmc:/jka/m5-witness.log "
                   "core=2 t=5000 build=Jedi Knight M5B12"))
        check("second tag tracked independently",
              _wait_until(lambda: "JK/17" in core.tags))

        # v2 frames: complete + dropped-whole
        w, h = 200, 120
        pixels = bytearray()
        for i in range(w * h):
            v = (i * 7) & 0xFFFF
            pixels += bytes((v & 0xFF, (v >> 8) & 0xFF))
        pixels = bytes(pixels)
        chunks = (len(pixels) + wcore.CHUNK_PAYLOAD_MAX - 1) \
            // wcore.CHUNK_PAYLOAD_MAX
        send("SAM/31 W2SHOT frame=1 w=%d h=%d fmt=RGB565 chunks=%d "
             "bytes=%d t=100500 reason=periodic"
             % (w, h, chunks, len(pixels)))
        for idx in reversed(range(chunks)):
            off = idx * wcore.CHUNK_PAYLOAD_MAX
            head = ("SAM/31 W2CHUNK frame=1 idx=%d off=%d"
                    % (idx, off)).encode("utf-8")
            send_bytes(head + b"\n" + pixels[off:off + wcore.CHUNK_PAYLOAD_MAX])
        check("v2 frame reassembled from out-of-order chunks",
              _wait_until(lambda: st.latest_frame is not None))
        fr = st.latest_frame
        check("frame bytes exact",
              fr is not None and fr.data == pixels and fr.frame_id == 1)
        send("SAM/31 W2SHOT frame=2 w=%d h=%d fmt=RGB565 chunks=%d "
             "bytes=%d t=101000 reason=park" % (w, h, chunks, len(pixels)))
        for idx in range(chunks):
            if idx == 7:
                continue
            off = idx * wcore.CHUNK_PAYLOAD_MAX
            head = ("SAM/31 W2CHUNK frame=2 idx=%d off=%d"
                    % (idx, off)).encode("utf-8")
            send_bytes(head + b"\n" + pixels[off:off + wcore.CHUNK_PAYLOAD_MAX])
        time.sleep(0.9)
        core.tick(time.monotonic())
        check("incomplete frame dropped whole",
              st.frames_dropped >= 1
              and st.latest_frame is not None
              and st.latest_frame.frame_id == 1)

        # chunk-level receipts (FRAME-DIAGNOSIS.md): the counters
        # that would have separated "the wire ate the chunks" from
        # "the format is wrong" on B32's hardware run.
        check("chunk receipts counted per frame",
              st.chunks_seen == 69
              and st.chunks_got_total == 69
              and st.chunks_expected_total == 70)
        check("last frame failure names the shortfall",
              st.last_frame_fail is not None
              and "frame 2" in st.last_frame_fail
              and "34 of 35" in st.last_frame_fail)
        send_bytes(b"SAM/31 W2CHUNK frame=99 idx=0 off=0\n" + b"\x00" * 16)
        # UDP delivery to the receiver thread is asynchronous: wait for
        # the datagram to be counted instead of racing it
        _t_end = time.monotonic() + 3.0
        while st.chunks_seen < 70 and time.monotonic() < _t_end:
            time.sleep(0.02)
        check("orphan chunk (no live header) counted, not silent",
              st.chunks_orphan == 1 and st.chunks_seen == 70)
        check("receive buffer raised past the OS default",
              core.rcvbuf is not None and core.rcvbuf > 65536)

        sam_caps = glob.glob(os.path.join(outdir, "witness-SAM-31-*.log"))
        jk_caps = glob.glob(os.path.join(outdir, "witness-JK-17-*.log"))
        check("per-tag capture files use the standing pattern",
              len(sam_caps) == 1 and len(jk_caps) == 1)
    finally:
        core.close()
        tx.close()

    # ---------------------------------------------------------------
    # Part 2: the session library over stored captures.
    # ---------------------------------------------------------------
    lib_dir = tempfile.mkdtemp(prefix="witness3-library-")

    def cap_line(s):
        return s + "\n"

    parked = os.path.join(lib_dir, "witness-SAM-31-20261206-190501.log")
    with open(parked, "w", encoding="utf-8") as fh:
        fh.write(cap_line("SAM/31 W31HEAD file=sdmc:/sam3ds/x.log "
                          "core=2 t=1000 build=Serious Sam 3DS Build 31"))
        fh.write(cap_line("SAM/31 W31NET udp 255.255.255.255:39731 "
                          "(socInit rc=00000000)"))
        net = [2]
        seq = [10]

        def sample(t, dwell, wp="FRAME_BEGIN(1)", skip=0):
            net[0] += 1 + skip
            seq[0] += 500
            return ("SAM/31 W31 t=%d seq=%d wp=%s dwell=%d engwp=%s "
                    "engdwell=%d engframes=50 frames=51 draws=900 "
                    "staged=1 gxsub=1 ringoff=0 cmdbuf=1 trace=0 "
                    "gxq=1/32 net=%d/0"
                    % (t, seq[0], wp, dwell, wp, dwell, net[0]))
        fh.write(cap_line(sample(2000, 30)))
        fh.write(cap_line(sample(3000, 40)))
        fh.write(cap_line(sample(4000, 2600, wp="RENDER_START(2)")))
        # the ring dump for the episode: 3 lines, each a datagram
        for i in range(3):
            net[0] += 1
            fh.write(cap_line(
                "SAM/31 W31RING seq=%d wp=RENDER_START(2) t=%d "
                "engframes=50 draws=900" % (seq[0] - 100 + i, 3500 + i)))
        fh.write(cap_line(sample(5000, 3400, wp="RENDER_START(2)")))
        fh.write(cap_line(sample(6000, 30)))
        # a 3-datagram hole before the last sample
        fh.write(cap_line(sample(7000, 25, skip=3)))
        net[0] += 1
        fh.write(cap_line("SAM/31 W31END t=8000 seq=%d net=%d/0"
                          % (seq[0], net[0])))

    clean = os.path.join(lib_dir, "witness-JK-17-20261206-200501.log")
    with open(clean, "w", encoding="utf-8") as fh:
        fh.write(cap_line("JK/17 W31HEAD file=sdmc:/jka/x.log core=2 "
                          "t=100 build=Jedi Knight"))
        fh.write(cap_line("JK/17 W31 t=200 seq=5 wp=FRAME_BEGIN(1) "
                          "dwell=10 engwp=FRAME_BEGIN(1) engdwell=10 "
                          "engframes=9 frames=9 draws=9 staged=1 gxsub=1 "
                          "ringoff=0 cmdbuf=1 trace=0 gxq=1/32 net=2/0"))
        fh.write(cap_line("JK/17 W31END t=300 seq=6 net=3/0"))

    lib = wsessions.SessionLibrary(lib_dir)
    sessions = lib.scan()
    check("library indexes both captures", len(sessions) == 2,
          "found=%d" % len(sessions))
    by_game = {s.game: s for s in sessions}
    sam = by_game.get("SAM")
    jk = by_game.get("JK")
    check("parked session outcome + identity parsed",
          sam is not None and sam.outcome == wsessions.PARKED
          and sam.build == "31" and sam.core == 2
          and "Build 31" in sam.banner)
    check("park episode found with ring lines attached",
          sam is not None and len(sam.episodes) == 1
          and len(sam.episodes[0].ring_lines) == 3
          and sam.episodes[0].waypoint == "RENDER_START",
          "eps=%s" % (len(sam.episodes) if sam else None))
    check("session duration from console clock",
          sam is not None and abs(sam.duration_s - 7.0) < 0.01,
          "duration=%s" % (sam.duration_s if sam else None))
    check("stored gaps recomputed from net counters",
          sam is not None and sam.lost_packets == 3,
          "lost=%s" % (sam.lost_packets if sam else None))
    check("clean session outcome",
          jk is not None and jk.outcome == wsessions.CLEAN
          and jk.line_count == 3)
    check("library search filters",
          len(lib.search("jedi")) == 1 and len(lib.search("SAM")) == 1
          and len(lib.search("")) == 2)
    check("index cache file written",
          os.path.exists(os.path.join(lib_dir, wsessions.INDEX_NAME)))

    # ---------------------------------------------------------------
    # Part 3: settings roundtrip (in a temp app dir is not possible
    # without touching the real one -- verify load() shape instead).
    # ---------------------------------------------------------------
    loaded = wsettings.load()
    check("settings load with all defaults present",
          all(k in loaded for k in wsettings.DEFAULTS)
          and loaded["port"] == int(loaded["port"]))

    # ---------------------------------------------------------------
    # Part 4: personalization storage -- verdicts, summaries,
    # export bundles, plain-language phases, sound-cue module.
    # ---------------------------------------------------------------
    import wevidence
    import wphases
    import wsound

    check("sound setting present and defaults on",
          loaded.get("sound_cues") is True)
    wsound.enabled = True
    try:
        wsound.cue_crashed()
        wsound.cue_disconnected()
        wsound.cue_recovered()
        cues_ok = True
    except Exception:
        cues_ok = False
    check("sound cues callable (no-op off Windows)", cues_ok)

    check("waypoints speak plain language",
          wphases.plain_waypoint("SWAP_RET") == "between frames"
          and wphases.plain_waypoint("RENDER_START")
          == "in game, drawing"
          and wphases.plain_waypoint("FENCE_IN")
          == "in game, waiting on the GPU"
          and wphases.plain_waypoint("SOME_NEW_WP") == "some new wp"
          and wphases.plain_waypoint(None) == "unknown")

    store_dir = tempfile.mkdtemp(prefix="witness3-verdicts-")
    store = wevidence.VerdictStore(store_dir)
    fname = os.path.basename(parked)
    check("verdict unset reads back empty",
          store.get(fname) is None and store.verdict_of(fname) is None)
    store.set(fname, wevidence.LOCKED, note="froze in the flyover")
    rec = store.get(fname)
    check("verdict set + note stored",
          rec is not None and rec["verdict"] == wevidence.LOCKED
          and rec["note"] == "froze in the flyover"
          and bool(rec.get("set_at")))
    store2 = wevidence.VerdictStore(store_dir)   # fresh instance: disk
    rec2 = store2.get(fname)
    check("verdict round-trips through the sidecar file",
          rec2 is not None and rec2["verdict"] == wevidence.LOCKED
          and rec2["note"] == "froze in the flyover"
          and os.path.exists(
              os.path.join(store_dir, wevidence.VERDICTS_NAME)))
    store2.set(fname, None)
    check("verdict clears",
          wevidence.VerdictStore(store_dir).get(fname) is None)
    store.set(fname, wevidence.WORKS, note="")

    summary = wevidence.summary_for_session(sam, store)
    check("summary carries the plain-words facts",
          sam is not None
          and "SAM / 31" in summary
          and "Ran: 7 s" in summary
          and "Outcome: locked up (the engine parked)" in summary
          and "Last seen: between frames (FRAME_BEGIN)" in summary
          and "Packets lost: 3 in 1 gap(s)" in summary
          and "Nate's verdict: Works" in summary,
          "summary=%r" % summary)
    summary_no_v = wevidence.summary_for_session(jk, store)
    check("summary without a verdict says so",
          jk is not None and "Outcome: ended clean" in summary_no_v
          and "Packets lost: none" in summary_no_v
          and "Nate's verdict: not set" in summary_no_v)

    bundle = wevidence.export_bundle(sam, store)
    import zipfile
    with zipfile.ZipFile(bundle) as zf:
        names = zf.namelist()
        inside = zf.read("summary.txt").decode("utf-8")
    check("export bundle zips capture + summary.txt",
          os.path.basename(bundle).endswith("-bundle.zip")
          and os.path.basename(parked) in names
          and "summary.txt" in names
          and "Nate's verdict: Works" in inside)

    # ---------------------------------------------------------------
    # Part 5: the flight-recorder layer -- digest, ghost packet,
    # frame store + PNG, stream health, full-text search, build
    # history, index repair, disk guard, malformed packets.
    # ---------------------------------------------------------------
    import datetime as _dt
    import shutil as _shutil

    import wdigest
    import wframes
    import whealth
    import whistory
    import wmaint
    import wpacket
    import wsearch

    digest = wdigest.build_digest(sam, store)
    check("digest leads with the verdict-digest header",
          digest.startswith("THE WITNESS -- VERDICT DIGEST"))
    check("digest carries the summary, episode waypoint and ring",
          "Packets lost: 3 in 1 gap(s)" in digest
          and "RENDER_START" in digest and "W31RING" in digest)
    digest_path = wdigest.write_digest(sam, store)
    check("digest writes beside the capture",
          os.path.exists(digest_path)
          and digest_path.endswith("-digest.txt"))
    digest_jk = wdigest.build_digest(jk, store)
    check("clean session's digest says it never parked",
          "park" in digest_jk.lower()
          and "RENDER_START" not in digest_jk)

    fdir = tempfile.mkdtemp(prefix="witness3-frames-")
    fstore = wframes.FrameStore(fdir)
    stem = "witness-SAM-31-20261206-190501"
    fr = wcore.Frame("SAM/31", 7, 4, 3, "RGB565", bytes(range(24)),
                     None, _dt.datetime.now())
    saved = fstore.save_frame(stem, fr)
    png_ok = False
    if saved and os.path.exists(saved):
        with open(saved, "rb") as fh:
            png_ok = fh.read(8) == b"\x89PNG\r\n\x1a\n"
    check("frame store saves a real PNG", png_ok)
    pin1 = fstore.pin_frame(stem, fr)
    pin1_bytes = None
    if pin1:
        with open(pin1, "rb") as fh:
            pin1_bytes = fh.read()
    pin2 = fstore.pin_frame(stem, fr)
    pin2_ok = bool(pin1 and pin2 and pin1 != pin2
                   and os.path.exists(pin1) and os.path.exists(pin2))
    if pin1:
        with open(pin1, "rb") as fh:
            pin2_ok = pin2_ok and fh.read() == pin1_bytes
    check("pinned park frame is never overwritten", pin2_ok)
    bad_fr = wcore.Frame("SAM/31", 8, 4, 3, "RGB565", b"\x00\x01",
                         None, _dt.datetime.now())
    check("malformed frame buffer is refused, not saved",
          fstore.save_frame(stem, bad_fr) is None
          and fstore.pin_frame(stem, bad_fr) is None)

    packet = wpacket.make_ghost_packet(
        sam, store, frames_dir=fstore.session_dir(stem))
    import zipfile as _zipfile
    with _zipfile.ZipFile(packet) as zf:
        names = zf.namelist()
    check("ghost packet name + contents are the full evidence",
          os.path.basename(packet).startswith("ghostpacket-SAM-31-")
          and os.path.basename(parked) in names
          and "digest.txt" in names and "summary.txt" in names
          and "verdict.txt" in names
          and any(n.startswith("frames/") for n in names),
          "names=%s" % (names,))

    tr = whealth.HealthTracker()
    for i in range(20):
        tr.note(1000.0 + i, 100 + 4 * i, 0)
    check("health: clean stream rates good",
          abs((tr.rate(1019.0) or 0) - 4.0) < 0.6
          and tr.loss_pct(1019.0) == 0.0
          and tr.quality(1019.0) == whealth.GOOD,
          "summary=%s" % tr.summary(1019.0))
    tr2 = whealth.HealthTracker()
    for i in range(20):
        tr2.note(1000.0 + i, 100 + i, i)     # half the stream lost
    check("health: a half-lost stream reads bad",
          tr2.quality(1019.0) == whealth.BAD
          and (tr2.loss_pct(1019.0) or 0) > 40.0)
    check("health: silence is its own read",
          tr2.quality(1019.0, silent=True) == whealth.SILENT)

    hits, truncated = wsearch.search_captures(lib.sessions,
                                              "render_start")
    check("full-text search finds lines across captures",
          bool(hits) and not truncated
          and hits[0].filename == os.path.basename(parked)
          and any("W31RING" in h.text for h in hits),
          "hits=%d" % len(hits))
    hits_none, _t = wsearch.search_captures(lib.sessions,
                                            "no-such-string-xyz")
    check("full-text search misses cleanly", hits_none == [])

    hist = whistory.build_history(lib.sessions, store)
    check("build history groups game -> build -> runs",
          hist.get("SAM", {}).get("31", [{}])[0].get("outcome")
          == wsessions.PARKED
          and hist.get("JK", {}).get("17", [{}])[0].get("verdict")
          is None)
    series = whistory.dwell_series(sam)
    check("compare series is session-relative",
          len(series) == len(sam.samples) and series[0][0] == 0.0)
    check("compare verdict names the shared park place",
          "RENDER_START" in whistory.compare_verdict(sam, jk)
          and len(whistory.park_points(sam)) == 1)

    rdir = tempfile.mkdtemp(prefix="witness3-repair-")
    _shutil.copy(parked, os.path.join(rdir, os.path.basename(parked)))
    with open(os.path.join(rdir, wsessions.INDEX_NAME), "w") as fh:
        fh.write("{ this is not json")
    check("corrupt index is detected",
          wmaint.index_status(rdir) == "corrupt")
    repaired, found_n = wmaint.repair_index(rdir)
    check("index self-repair quarantines + rebuilds",
          repaired and found_n == 1
          and wmaint.index_status(rdir) == "ok"
          and os.path.exists(os.path.join(
              rdir, wsessions.INDEX_NAME + ".corrupt")))
    repaired2, _n2 = wmaint.repair_index(rdir)
    check("healthy index is left alone", not repaired2)
    free_mb = wmaint.free_space_mb(lib_dir)
    check("disk guard reads free space",
          free_mb is not None and free_mb > 0
          and wmaint.disk_guard(lib_dir)[0] in ("ok", "warn",
                                                "critical"))

    # ---------------------------------------------------------------
    # Part 6: the W31LIVE heartbeat (Sam B33) -- tolerant parsing,
    # LOADING (load counters climbing under a frozen stamp path),
    # CRASHED once the heartbeat freezes too, STALE when the raw
    # counters move where the stamps are blind, and the library
    # reclassifying heartbeat-explained episodes as load time.
    # ---------------------------------------------------------------
    check("live parse tolerates garbage and unknown fields",
          wcore.parse_live({"rengframes": "abc", "bogus": "1",
                            "loaddone": "x"})["raw_sig"] is None
          and wcore.parse_live({})["load_active"] is False
          and wcore.parse_live(
              {"rawdraws": "7", "loadfrac": "62%"})["frac"] == 0.62)
    b33 = wcore.parse_live(
        {"live": "LOAD", "raweng": "42", "rawframes": "41",
         "rawdraws": "7", "rawstaged": "9", "bracket": "NewGame",
         "loadvalid": "1", "loaddone": "25", "loadtotal": "50",
         "loadkind": "1", "loadpct": "500",
         "loaddesc": "reading_the_world"},
        "W31LIVE t=1 loaddesc=reading_the_world")
    check("B33 wire format parses (patch 40, reconciled)",
          b33["raw_sig"][0] == ("engframes", 42)
          and b33["frac"] == 0.5          # loadpct is per-mille
          and b33["bracket"] == "NewGame"
          and b33["load_active"] is True
          and b33["desc"] == "reading_the_world")
    check("bracket is ground truth; '-' and invalid counts are not",
          wcore.parse_live({"bracket": "NewGame",
                            "loadvalid": "0"})["load_active"] is True
          and wcore.parse_live({"bracket": "-",
                                "loaddesc": "-"})["desc"] is None
          and wcore.parse_live(
              {"loadvalid": "0", "loaddone": "5",
               "loadtotal": "9"})["done"] is None)

    outdir33 = tempfile.mkdtemp(prefix="witness3-live33-")
    core3 = wcore.WitnessCore(outdir=outdir33, port=0,
                              frame_timeout=0.4)
    s33 = [100, 5000, 123456, 4]     # stamp-path counters
    r33 = [100, 5000, 90000, 4]      # heartbeat raw counters
    ld33 = [0]                       # heartbeat load done counter
    sent33 = [0]

    def send33(line):
        core3.handle_datagram(line.encode("utf-8"),
                              time.monotonic())

    def w31_33(move=True, engwp="FRAME_BEGIN(1)", dwell=20):
        sent33[0] += 1
        if move:
            s33[0] += 3
            s33[1] += 900
            s33[2] += 4096
            s33[3] += 1
        return ("SAM/33 W31 t=%d seq=%d wp=%s dwell=%d engwp=%s "
                "engdwell=%d engframes=%d frames=101 draws=%d "
                "staged=%d gxsub=%d ringoff=0 cmdbuf=200 trace=0 "
                "gxq=2/32 net=%d/0"
                % (300000 + sent33[0] * 250, sent33[0], engwp,
                   dwell, engwp, dwell, s33[0], s33[1], s33[2],
                   s33[3], sent33[0]))

    def live33(mode="flow", raw_move=False, load_move=False):
        # the exact B33 wire format (Sam patch 40): the console's
        # discriminator label, the raw counters, the bracket
        # ground truth, per-mille load progress, token desc
        sent33[0] += 1
        if raw_move:
            r33[0] += 3
            r33[1] += 900
            r33[2] += 4096
            r33[3] += 1
        if load_move:
            ld33[0] += 5
        if mode == "load" or mode == "loadfrozen":
            live_v, bracket, valid = "LOAD", "NewGame", 1
            done, pct, desc = ld33[0], ld33[0] * 20, \
                "reading_the_world"
        elif mode == "done":
            live_v, bracket, valid = "STILL", "-", 1
            done, pct, desc = 50, 1000, "-"
        elif mode == "move":
            live_v, bracket, valid = "MOVE", "-", 0
            done, pct, desc = 0, 0, "-"
        else:   # flow
            live_v, bracket, valid = "FLOW", "-", 0
            done, pct, desc = 0, 0, "-"
        return ("SAM/33 W31LIVE t=%d live=%s raweng=%d "
                "rawframes=%d rawdraws=%d rawstaged=%d "
                "bracket=%s loadvalid=%d loaddone=%d "
                "loadtotal=50 loadkind=1 loadpct=%d loaddesc=%s"
                % (300000 + sent33[0] * 250, live_v, r33[0],
                   r33[1], r33[2], r33[3], bracket, valid, done,
                   pct, desc))

    def drain33():
        evs = []
        while not core3.events.empty():
            evs.append(core3.events.get())
        return evs

    try:
        send33("SAM/33 W31HEAD file=sdmc:/sam3ds/build33-witness.log "
               "core=2 t=299000 build=Serious Sam 3DS Build 33")
        st33 = core3.tags.get("SAM/33")
        # flow: stamps and heartbeat moving together
        for _i in range(4):
            send33(w31_33(move=True))
            send33(live33("flow", raw_move=True))
            time.sleep(0.2)
        check("B33 flow (stamps + heartbeat moving) reads WORKING",
              st33 is not None and st33.base_state == wcore.WORKING)
        # load: stamps freeze at the pump; the heartbeat's raw
        # counters freeze too, but its load counters climb under
        # an open NewGame bracket
        for _i in range(5):
            send33(w31_33(move=False, engwp="PACING(14)",
                          dwell=90000))
            send33(live33("load", load_move=True))
            time.sleep(0.2)
        # ...then the counters stop ticking (a long bare phase --
        # Sam's pass-2 read shape) while the bracket stands open:
        # ground truth alone must sustain LOADING
        for _i in range(3):
            send33(w31_33(move=False, engwp="PACING(14)",
                          dwell=100000))
            send33(live33("loadfrozen"))
            time.sleep(0.2)
        check("frozen stamps + load evidence read LOADING",
              st33.base_state == wcore.LOADING
              and st33.display_state(time.monotonic())
              == wcore.LOADING,
              "state=%s" % st33.base_state)
        check("an open bracket alone sustains LOADING",
              st33.base_state == wcore.LOADING
              and st33._bracket_open_now())
        check("load note speaks the console's own words",
              st33.load_note().startswith(
                  "loading — reading the world"),
              "note=%s" % st33.load_note())
        check("LOADING never fires the crash alert",
              not any(e[0] == "crashed" for e in drain33()))
        # the load completes and THEN everything freezes: the
        # heartbeat is frozen too -- a true crash again
        crashed33 = False
        for _i in range(20):
            send33(w31_33(move=False, engwp="PACING(14)",
                          dwell=120000))
            send33(live33("done"))
            if st33.base_state == wcore.CRASHED:
                crashed33 = True
                break
            time.sleep(0.2)
        check("load over + heartbeat frozen reads CRASHED",
              crashed33, "state=%s" % st33.base_state)
        check("crash alert fired exactly once for the B33 tag",
              sum(1 for e in drain33() if e[0] == "crashed") == 1)
        # the stamps stay frozen but the raw counters start
        # moving: the engine is alive where the stamps are blind
        for _i in range(4):
            send33(live33("move", raw_move=True))
            time.sleep(0.2)
        check("raw counters moving under frozen stamps read STALE",
              st33.base_state == wcore.STALE
              and st33.display_state(time.monotonic())
              == wcore.STALE,
              "state=%s" % st33.base_state)
        check("STALE wording blames the witness, not the game",
              "can't see the engine" in st33.stale_note())
        check("the downgrade to STALE does not re-alert",
              not any(e[0] == "crashed" for e in drain33()))
        send33(w31_33(move=True))
        check("stamps moving again read WORKING at once",
              st33.base_state == wcore.WORKING)
        send33("SAM/33 W31END t=400000 seq=%d net=%d/0"
               % (sent33[0] + 1, sent33[0] + 1))
        check("disconnect note remembers a stale-free ending",
              st33.disconnect_note() == "last seen WORKING",
              "note=%s" % st33.disconnect_note())
    finally:
        core3.close()

    # library: a B33 capture whose long dwell episode is a load
    lib33_dir = tempfile.mkdtemp(prefix="witness3-library33-")
    cap33 = os.path.join(lib33_dir,
                         "witness-SAM-33-20261206-210501.log")
    with open(cap33, "w", encoding="utf-8") as fh:
        fh.write(cap_line("SAM/33 W31HEAD file=sdmc:/sam3ds/x.log "
                          "core=2 t=1000 build=Serious Sam 3DS "
                          "Build 33"))
        n33 = [2]

        def s33_line(t, dwell, wp="FRAME_BEGIN(1)"):
            n33[0] += 1
            return ("SAM/33 W31 t=%d seq=%d wp=%s dwell=%d engwp=%s "
                    "engdwell=%d engframes=50 frames=51 draws=900 "
                    "staged=1 gxsub=1 ringoff=0 cmdbuf=1 trace=0 "
                    "gxq=1/32 net=%d/0"
                    % (t, t, wp, dwell, wp, dwell, n33[0]))

        def l33_line(t, done, pct, live_v="LOAD",
                     bracket="NewGame", desc="reading_the_world"):
            n33[0] += 1
            return ("SAM/33 W31LIVE t=%d live=%s raweng=50 "
                    "rawframes=51 rawdraws=900 rawstaged=1 "
                    "bracket=%s loadvalid=1 loaddone=%d "
                    "loadtotal=50 loadkind=1 loadpct=%d "
                    "loaddesc=%s"
                    % (t, live_v, bracket, done, pct, desc))
        fh.write(cap_line(s33_line(2000, 30)))
        fh.write(cap_line(s33_line(3000, 40)))
        fh.write(cap_line(l33_line(3500, 0, 0)))
        # the load: five seconds of high dwell, load counters
        # climbing the whole way through it
        fh.write(cap_line(s33_line(4000, 3000, wp="PACING(14)")))
        fh.write(cap_line(l33_line(4500, 10, 200)))
        fh.write(cap_line(s33_line(5000, 4000, wp="PACING(14)")))
        fh.write(cap_line(l33_line(5500, 20, 400)))
        fh.write(cap_line(s33_line(6000, 5000, wp="PACING(14)")))
        fh.write(cap_line(l33_line(6500, 30, 600)))
        fh.write(cap_line(s33_line(7000, 6000, wp="PACING(14)")))
        fh.write(cap_line(l33_line(7500, 40, 800)))
        fh.write(cap_line(s33_line(9000, 8000, wp="PACING(14)")))
        fh.write(cap_line(l33_line(9500, 50, 1000, live_v="FLOW",
                                   bracket="-", desc="-")))
        fh.write(cap_line(s33_line(10000, 30)))
        # a true park: high dwell, heartbeat frozen solid
        fh.write(cap_line(s33_line(11000, 3000, wp="SWAP_RET(5)")))
        fh.write(cap_line(l33_line(11500, 50, 1000, live_v="STILL",
                                   bracket="-", desc="-")))
        fh.write(cap_line(s33_line(12000, 4000, wp="SWAP_RET(5)")))
        fh.write(cap_line(l33_line(12500, 50, 1000, live_v="STILL",
                                   bracket="-", desc="-")))
        fh.write(cap_line(s33_line(14000, 6000, wp="SWAP_RET(5)")))
        n33[0] += 1
        fh.write(cap_line("SAM/33 W31END t=15000 seq=15000 net=%d/0"
                          % n33[0]))

    cap34 = os.path.join(lib33_dir,
                         "witness-SAM-34-20261206-220501.log")
    with open(cap34, "w", encoding="utf-8") as fh:
        fh.write(cap_line("SAM/34 W31HEAD file=sdmc:/sam3ds/x.log "
                          "core=2 t=1000 build=Serious Sam 3DS "
                          "Build 34"))
        fh.write(cap_line("SAM/34 W31 t=2000 seq=2000 "
                          "wp=FRAME_BEGIN(1) dwell=30 "
                          "engwp=FRAME_BEGIN(1) engdwell=30 "
                          "engframes=50 frames=51 draws=900 staged=1 "
                          "gxsub=1 ringoff=0 cmdbuf=1 trace=0 "
                          "gxq=1/32 net=3/0"))
        fh.write(cap_line("SAM/34 W31LIVE t=2500 live=LOAD "
                          "raweng=50 rawframes=51 rawdraws=900 "
                          "rawstaged=1 bracket=NewGame loadvalid=1 "
                          "loaddone=0 loadtotal=10 loadkind=1 "
                          "loadpct=0 loaddesc=reading_the_world"))
        fh.write(cap_line("SAM/34 W31 t=3000 seq=3000 "
                          "wp=PACING(14) dwell=3000 engwp=PACING(14) "
                          "engdwell=3000 engframes=50 frames=51 "
                          "draws=900 staged=1 gxsub=1 ringoff=0 "
                          "cmdbuf=1 trace=0 gxq=1/32 net=5/0"))
        fh.write(cap_line("SAM/34 W31LIVE t=3500 live=LOAD "
                          "raweng=50 rawframes=51 rawdraws=900 "
                          "rawstaged=1 bracket=NewGame loadvalid=1 "
                          "loaddone=5 loadtotal=10 loadkind=1 "
                          "loadpct=500 loaddesc=reading_the_world"))
        fh.write(cap_line("SAM/34 W31 t=5000 seq=5000 "
                          "wp=PACING(14) dwell=5000 engwp=PACING(14) "
                          "engdwell=5000 engframes=50 frames=51 "
                          "draws=900 staged=1 gxsub=1 ringoff=0 "
                          "cmdbuf=1 trace=0 gxq=1/32 net=7/0"))
        fh.write(cap_line("SAM/34 W31END t=6000 seq=6000 net=8/0"))

    lib33 = wsessions.SessionLibrary(lib33_dir)
    sessions33 = lib33.scan()
    by33 = {s.game + "/" + s.build: s for s in sessions33}
    s_33 = by33.get("SAM/33")
    s_34 = by33.get("SAM/34")
    check("heartbeat-explained episode files as load time",
          s_33 is not None and len(s_33.load_episodes) == 1
          and abs(s_33.load_time_s - 5.0) < 0.01
          and s_33.load_episodes[0].desc == "reading_the_world",
          "load_time=%s" % (s_33.load_time_s if s_33 else None))
    check("the unexplained episode stays a park; outcome PARKED",
          s_33 is not None and len(s_33.episodes) == 1
          and s_33.episodes[0].waypoint == "SWAP_RET"
          and s_33.outcome == wsessions.PARKED)
    check("a load-only session is CLEAN, never PARKED",
          s_34 is not None and len(s_34.episodes) == 0
          and len(s_34.load_episodes) == 1
          and s_34.outcome == wsessions.CLEAN)
    digest33 = wdigest.build_digest(s_33, store)
    check("digest gains the time-loading figure + LOADING section",
          "Time loading: 5 s" in digest33
          and "LOADING" in digest33
          and "reading_the_world" in digest33)
    summary33 = wevidence.summary_for_session(s_33, store)
    check("summary gains the time-loading line",
          "Time loading: 5 s" in summary33)

    import wtray
    idir = tempfile.mkdtemp(prefix="witness3-icons-")
    icon_paths = wtray.state_icon_paths(idir)
    ico_ok = False
    try:
        with open(icon_paths["CRASHED"], "rb") as fh:
            _res, _typ, _count = struct.unpack("<HHH", fh.read(6))
        ico_ok = _res == 0 and _typ == 1 and _count >= 1
    except (OSError, KeyError, struct.error):
        ico_ok = False
    check("tray state icons generate as valid ICOs",
          ico_ok and len(icon_paths) == 4)
    check("tray fallback PNGs are valid PNGs",
          all(wtray.state_png_bytes(s, size=48)[:8]
              == b"\x89PNG\r\n\x1a\n"
              for s in ("WORKING", "CRASHED", "DISCONNECTED", "WARN")))
    _tray = wtray.TrayIcon()
    if os.name != "nt":
        check("tray is a graceful no-op off Windows",
              _tray.start() is False and not _tray.available)
    else:
        # on Windows start() really registers a tray icon, which a
        # headless selftest must not do (it also made this check
        # fail on the very PC the app is for)
        check("tray: not started by the headless selftest, state "
              "calls are safe before start",
              not _tray.available)
    _tray.set_state("CRASHED")
    _tray.stop()

    mdir = tempfile.mkdtemp(prefix="witness3-malformed-")
    core2 = wcore.WitnessCore(outdir=mdir, port=0, frame_timeout=0.2)
    try:
        core2.handle_datagram(b"\x00\xff\xfe untagged garbage",
                              time.monotonic())
        core2.handle_datagram(
            b"SAM/31 W2SHOT frame=1 w=400 h=240 fmt=RGB565 "
            b"chunks=10 bytes=999999999 t=1", time.monotonic())
        core2.handle_datagram(
            b"SAM/31 W2SHOT frame=2 w=99999 h=240 fmt=RGB565 "
            b"chunks=1 bytes=100 t=1", time.monotonic())
        core2.handle_datagram(
            b"SAM/31 W31 t=5 seq=1 wp=FRAME_BEGIN(1) dwell=1 "
            b"engwp=FRAME_BEGIN(1) engdwell=1 engframes=1 frames=1 "
            b"draws=1 staged=1 gxsub=1 net=1/0", time.monotonic())
        check("malformed packets never kill the core",
              "SAM/31" in core2.tags
              and core2.tags["SAM/31"].lines >= 1)
        check("absurd frame headers are rejected, not allocated",
              len(core2.assembler.pending) == 0)
    finally:
        core2.close()

    # ---------------------------------------------------------------
    # Part 7: protocol v3 live view -- tile-delta assembly with
    # partial display and ACK base sync, the auto-discovery
    # beacon, and the run recorder (LIVE-VIEW-DESIGN.md).
    # ---------------------------------------------------------------
    import queue as _queue
    import wvideo

    vdir = tempfile.mkdtemp(prefix="witness3-video-")
    vcore = wcore.WitnessCore(outdir=vdir, port=0)
    sent_back = []
    vcore.send_back = lambda addr, text: \
        sent_back.append((addr, text)) or True
    ADDR = ("127.0.0.1", 40001)
    VTAG = "SAM/34"
    vnow = [1000.0]

    def drain_events(core):
        out = []
        while True:
            try:
                out.append(core.events.get_nowait())
            except _queue.Empty:
                return out

    def make_vframe(fill):
        buf = bytearray(wvideo.FRAME_BYTES)
        for t in range(wvideo.NTILES):
            v = fill.get(t, 0)
            col = (t % wvideo.COLS) * wvideo.TILE_W
            row = (t // wvideo.COLS) * wvideo.TILE_H
            for r in range(wvideo.TILE_H):
                off = ((row + r) * wvideo.VIDEO_W + col) * 2
                buf[off:off + wvideo.TILE_W * 2] = \
                    bytes([v]) * (wvideo.TILE_W * 2)
        return bytes(buf)

    def tile_stream(frame, tiles):
        out = bytearray()
        for t in tiles:
            col = (t % wvideo.COLS) * wvideo.TILE_W
            row = (t // wvideo.COLS) * wvideo.TILE_H
            for r in range(wvideo.TILE_H):
                off = ((row + r) * wvideo.VIDEO_W + col) * 2
                out += frame[off:off + wvideo.TILE_W * 2]
        return bytes(out)

    def send_video(frame_id, frame, tiles, key=False, base=None,
                   drop_chunks=()):
        stream = tile_stream(frame, tiles)
        nch = max(1, (len(stream) + 1371) // 1372)
        if key:
            head = ("%s W2VID frame=%d w=200 h=120 fmt=RGB565 "
                    "enc=TDELTA key=1 chunks=%d bytes=%d t=%d"
                    % (VTAG, frame_id, nch, len(stream),
                       int(vnow[0] * 1000)))
        else:
            bitmap = bytearray(15)
            for t in tiles:
                bitmap[t // 8] |= (1 << (t % 8))
            head = ("%s W2VID frame=%d w=200 h=120 fmt=RGB565 "
                    "enc=TDELTA key=0 base=%d map=%s chunks=%d "
                    "bytes=%d t=%d"
                    % (VTAG, frame_id, base, bitmap.hex(), nch,
                       len(stream), int(vnow[0] * 1000)))
        vcore.handle_datagram(head.encode(), vnow[0], ADDR)
        for idx in range(nch):
            if idx in drop_chunks:
                continue
            payload = stream[idx * 1372:(idx + 1) * 1372]
            d = ("%s W2VCHUNK frame=%d idx=%d off=%d"
                 % (VTAG, frame_id, idx, idx * 1372)).encode() \
                + b"\n" + payload
            vcore.handle_datagram(d, vnow[0], ADDR)

    frame_a = make_vframe({})
    frame_b = make_vframe({3: 0x11, 40: 0x22, 119: 0x33})
    send_video(1, frame_a, list(range(wvideo.NTILES)), key=True)
    evs = [e for e in drain_events(vcore) if e[0] == "video"]
    check("video keyframe assembles complete",
          len(evs) == 1 and evs[0][2].complete
          and evs[0][2].data == frame_a)
    check("completed frame ACKs its id to the console",
          (ADDR, "SAM/34 W2ACK frame=1") in sent_back)
    send_video(2, frame_b, [3, 40, 119], base=1)
    evs = [e for e in drain_events(vcore) if e[0] == "video"]
    check("tile-delta frame composites onto the ACKed base",
          len(evs) == 1 and evs[0][2].complete
          and evs[0][2].data == frame_b
          and (ADDR, "SAM/34 W2ACK frame=2") in sent_back)
    # partial: tile 119's stream span straddles the dropped chunk
    frame_c = make_vframe({0: 0x44, 30: 0x55, 60: 0x66, 119: 0x77})
    merged = bytearray(frame_b)
    for t in (0, 30, 60):
        col = (t % wvideo.COLS) * wvideo.TILE_W
        row = (t // wvideo.COLS) * wvideo.TILE_H
        for r in range(wvideo.TILE_H):
            off = ((row + r) * wvideo.VIDEO_W + col) * 2
            merged[off:off + wvideo.TILE_W * 2] = \
                frame_c[off:off + wvideo.TILE_W * 2]
    send_video(3, frame_c, [0, 30, 60, 119], base=2,
               drop_chunks=(1,))
    vnow[0] += 0.25
    vcore.tick(vnow[0])
    evs = [e for e in drain_events(vcore) if e[0] == "video"]
    check("partial frame displays its arrived tiles, base intact",
          len(evs) == 1 and not evs[0][2].complete
          and evs[0][2].data == bytes(merged))
    check("partial frame never advances the ACK base",
          (ADDR, "SAM/34 W2ACK frame=3") not in sent_back
          and vcore.vasm.acked_id(VTAG) == 2)
    send_video(4, frame_c, [0], base=999)
    evs = [e for e in drain_events(vcore) if e[0] == "video"]
    check("delta against an unheld base is refused whole",
          not evs
          and vcore.vasm.tags[VTAG].mismatch == 1)
    vcore.set_video_mode(VTAG, "live", rate=5)
    check("mode request goes to the tag's own source address",
          (ADDR, "SAM/34 W2MODE mode=live rate=5") in sent_back)
    vcore.handle_datagram(
        b"SAM/35 W31 t=1 seq=1 wp=FRAME_BEGIN(1) dwell=1 "
        b"engwp=FRAME_BEGIN(1) engdwell=1 engframes=1 frames=1 "
        b"draws=1 staged=1 gxsub=1 net=1/0", vnow[0], ADDR)
    sent_back.clear()
    vcore.set_video_mode("SAM/35", "live", rate=5)
    check("entering live with no base asks for a keyframe",
          (ADDR, "SAM/35 W2ACK frame=0 key=1") in sent_back)
    vcore.handle_datagram(b"W2BEACON v=3 port=39731", vnow[0], ADDR)
    check("a heard beacon is never filed or tagged",
          "UNTAGGED" not in vcore.tags)
    vcore.close()

    # the beacon itself: emitted from the listener socket while
    # listening, on the discovery cadence. This sandbox blocks
    # UDP sendto outright (Errno 1 -- the same wall Part 1's
    # feeder falls back around), so the socket is stubbed with a
    # recorder and tick() is driven by hand; the over-the-wire
    # send is the same one-line sendto the whole stream uses.
    class _FakeSock(object):
        def __init__(self):
            self.sent = []

        def sendto(self, data, dest):
            self.sent.append((data, dest))
            return len(data)

    bdir = tempfile.mkdtemp(prefix="witness3-beacon-")
    bcore = wcore.WitnessCore(outdir=bdir, port=0)
    bcore.beacon_dest = ("127.0.0.1", 40009)
    bcore._running = True
    fake = _FakeSock()
    bcore._sock = fake
    bcore.port = 39731
    bcore.tick(10.0)
    bcore.tick(10.5)      # inside the cadence: no second beacon
    bcore.tick(12.5)      # past it: beacon again
    bcore._running = False
    bcore._sock = None
    beacons = [d for d, _dest in fake.sent
               if d.startswith(b"W2BEACON")]
    check("beacon emits while listening, on cadence, "
          "naming the witness port",
          len(beacons) == 2
          and all(dest == ("127.0.0.1", 40009)
                  for _d, dest in fake.sent)
          and b"port=39731" in beacons[0])

    # beacon send failures are surfaced, not swallowed (B34
    # verdict section 2.3): counted, kept in plain language, and
    # reported on the events queue -- first failure at once, then
    # rate-limited with the suppressed count summarised, and a
    # recovery event when sends work again.
    class _FailSock(object):
        def sendto(self, data, dest):
            raise OSError("simulated beacon failure")

    drain_events(bcore)
    bcore._sock = _FailSock()
    bcore._running = True
    bcore.tick(20.0)      # first failure: reported at once
    bcore.tick(22.0)      # inside the report window: suppressed
    bcore.tick(24.0)      # likewise
    errs = [e for e in drain_events(bcore) if e[0] == "beacon_error"]
    check("beacon send failure is surfaced, counted, rate-limited",
          len(errs) == 1 and errs[0][2] == 1
          and "simulated beacon failure" in errs[0][1]
          and bcore.beacon_failures == 3
          and bcore.beacon_last_error is not None
          and "simulated beacon failure" in bcore.beacon_last_error)
    bcore.tick(20.0 + wcore.BEACON_ERROR_REPORT_S + 1.0)
    errs = [e for e in drain_events(bcore) if e[0] == "beacon_error"]
    check("beacon failure reporting resumes after the window, "
          "summarising the suppressed failures",
          len(errs) == 1 and errs[0][2] == 4
          and "2 further failure(s)" in errs[0][1])
    bcore._sock = fake
    fake.sent = []
    bcore.tick(20.0 + wcore.BEACON_ERROR_REPORT_S + 4.0)
    evs = drain_events(bcore)
    check("beacon recovery is surfaced and resets the streak",
          any(e[0] == "beacon_recovered" and e[1] == 4 for e in evs)
          and any(d.startswith(b"W2BEACON") for d, _dest in fake.sent))
    bcore._running = False
    bcore._sock = None

    # the recorder: displayed frames -> PNG sequence + index
    rdir = tempfile.mkdtemp(prefix="witness3-rec-")
    rec = wvideo.VideoRecorder(rdir)
    import datetime as _dt
    fr1 = wvideo.VidFrame(VTAG, 2, 200, 120, frame_b, 5000,
                          _dt.datetime(2026, 12, 6, 23, 0, 0), True)
    fr2 = wvideo.VidFrame(VTAG, 3, 200, 120, bytes(merged), 5200,
                          _dt.datetime(2026, 12, 6, 23, 0, 1), False)
    p1 = rec.write(fr1)
    rec.write(fr2)
    entries = wvideo.load_video_index(rdir)
    check("recorder writes a real PNG sequence + index",
          os.path.exists(p1)
          and open(p1, "rb").read(8) == b"\x89PNG\r\n\x1a\n"
          and len(entries) == 2
          and entries[0]["frame"] == 2
          and entries[1]["partial"] is True)

    # ---------------------------------------------------------------
    # Part 8: the B33 terminal park, replayed as a capture (Sam
    # B33 verdict correction). Play with the heartbeat's raw
    # counters climbing, then a genuine freeze at HK_MENUGATE:
    # live=STILL and the raw counters frozen for 5:28, and the
    # capture ends mid-dwell (Nate powered off -- no W31END).
    # The library must file ONE park episode with its full
    # duration -- the earlier classifier compared signatures
    # against the pre-freeze baseline, read the straddle into
    # the freeze as "raw counters moved", and filed the whole
    # run as witness-stale time with zero episodes.
    # ---------------------------------------------------------------
    lib36_dir = tempfile.mkdtemp(prefix="witness3-library36-")
    cap36 = os.path.join(lib36_dir,
                         "witness-SAM-36-20261206-235501.log")
    with open(cap36, "w", encoding="utf-8") as fh:
        fh.write(cap_line("SAM/36 W31HEAD file=sdmc:/sam3ds/x.log "
                          "core=2 t=1000 build=Serious Sam 3DS "
                          "Build 36"))
        n36 = [0]

        def s36_line(t, dwell, engframes, draws, staged,
                     wp="FRAME_BEGIN(1)"):
            n36[0] += 1
            return ("SAM/36 W31 t=%d seq=%d wp=%s dwell=%d "
                    "engwp=%s engdwell=%d engframes=%d frames=101 "
                    "draws=%d staged=%d gxsub=1 ringoff=0 "
                    "cmdbuf=1 trace=0 gxq=1/32 net=%d/0"
                    % (t, n36[0], wp, dwell, wp, dwell, engframes,
                       draws, staged, n36[0]))

        def l36_line(t, live_v, raw):
            n36[0] += 1
            if live_v == "STILL":
                valid, done, pct = 1, 50, 1000
            else:
                valid, done, pct = 0, 0, 0
            return ("SAM/36 W31LIVE t=%d live=%s raweng=%d "
                    "rawframes=%d rawdraws=%d rawstaged=%d "
                    "bracket=- loadvalid=%d loaddone=%d "
                    "loadtotal=50 loadkind=1 loadpct=%d "
                    "loaddesc=-"
                    % (t, live_v, raw[0], raw[1], raw[2], raw[3],
                       valid, done, pct))

        # play: stamps and heartbeat counters climbing together
        fh.write(cap_line(s36_line(2000, 30, 100, 5000, 1000)))
        fh.write(cap_line(l36_line(2500, "FLOW",
                                   (100, 101, 5000, 1000))))
        fh.write(cap_line(s36_line(3000, 30, 103, 5900, 1400)))
        fh.write(cap_line(l36_line(3500, "FLOW",
                                   (103, 104, 5900, 1400))))
        fh.write(cap_line(s36_line(4000, 30, 106, 6800, 1900)))
        fh.write(cap_line(l36_line(4200, "FLOW",
                                   (104, 105, 6200, 1900))))
        # the freeze (t ~= 5000): every counter stops at the
        # values it reached; the heartbeat says STILL from here
        frozen = (106, 107, 6800, 2000)
        for t, dwell in ((7000, 2000), (67000, 62000),
                         (127000, 122000), (187000, 182000),
                         (247000, 242000), (307000, 302000),
                         (335000, 330000)):
            fh.write(cap_line(s36_line(t, dwell, 5587, 10158,
                                       13437888,
                                       wp="HK_MENUGATE(20)")))
            fh.write(cap_line(l36_line(t + 500, "STILL", frozen)))
        # no W31END: the stream ends mid-dwell (power-off)

    lib36 = wsessions.SessionLibrary(lib36_dir)
    s_36 = None
    for s in lib36.scan():
        if s.game == "SAM" and s.build == "36":
            s_36 = s
    check("terminal STILL ending in silence files as a park",
          s_36 is not None and s_36.outcome == wsessions.PARKED
          and len(s_36.episodes) == 1
          and s_36.episodes[0].waypoint == "HK_MENUGATE",
          "outcome=%s episodes=%s"
          % (s_36.outcome if s_36 else None,
             len(s_36.episodes) if s_36 else None))
    check("the park keeps its full 5:28; no stale time is filed",
          s_36 is not None
          and abs(s_36.episodes[0].duration_s - 328.0) < 0.01
          and s_36.stale_time_s == 0
          and len(s_36.stale_episodes) == 0
          and s_36.load_time_s == 0,
          "duration=%s stale=%s"
          % (s_36.episodes[0].duration_s if s_36 else None,
             s_36.stale_time_s if s_36 else None))
    digest36 = wdigest.build_digest(s_36, store) if s_36 else ""
    check("the digest shows the park, not a stale span",
          "HK_MENUGATE" in digest36
          and "Witness-stale" not in digest36)

    # ---------------------------------------------------------------
    # Part: the plain-English layer (wplain, Nate's Dec 8 ask).
    # Synthetic beats per game first, then tonight's B45 session
    # replayed whole -- the acceptance example. The replay merges
    # the witness capture (the spine) with the engine log's
    # anchored families (bad draws by frame=, watchdog stalls by
    # engframes=) -- the same pairing the Ghost Packet carries.
    # ---------------------------------------------------------------
    import re as _re
    import wplain

    def plain_texts(tr):
        return [text for _rel, text in tr.events]

    # -- Sam, synthetic: boot, a load, a catch, a census fire
    sam = wplain.PlainTranslator()
    sam.feed_line("SAM/99 W31HEAD file=sdmc:/sam3ds/build99-"
                  "witness.log core=2 t=100000 build=Serious Sam "
                  "3DS Build 99")
    sam.feed_line("SAM/99 W31LOAD newgame begin depth=1 "
                  "what=Levels/01_Hatshepsut.wld")
    sam.feed_line("SAM/99 W31LOAD stage=preload-brushes t=5000 "
                  "dt=29031")
    sam.feed_line("SAM/99 W31LOAD newgame end ok=1 depth=0 "
                  "dur=139354")
    sam.feed_line("SAM3DS B99 BADPOS #1 vtx=64 range=64 idx=96 "
                  "tex=721 dims=512x64 frame=100")
    sam.feed_line("SAM/99 W44CENSUS dwell=21788 cur=0 num=2 "
                  "last=0 max=32")
    texts = plain_texts(sam)
    check("plain: Sam boot, load and catch read in plain words",
          any(t.startswith("Started") for t in texts)
          and any(t == "Loading Hatshepsut..." for t in texts)
          and any(t.startswith("Hatshepsut loaded in 2:19")
                  and "brushes took 29 s" in t for t in texts)
          and any("bad draw was caught and dropped" in t
                  for t in texts)
          and any("census fire 1" in t for t in texts),
          " / ".join(texts))
    check("plain: unknown lines stay out of the plain feed",
          wplain.PlainTranslator().feed_line(
              "SAM/99 W31SOMETHING unknown=1") == [])

    # -- JK, synthetic: the M5B21/22 families
    jk = wplain.PlainTranslator()
    jk.feed_line("JK MODELDUMP map=yavin1 prev=(menu) models=9 "
                 "freed=19848006")
    jk.feed_line("jkaGL PACK16 rgb565=17 rgba4=0 saved=531328")
    jk.feed_line("JKBTM state=LOADING")
    jk.feed_line("GL jkaGL: texture 5: C3D_TexInit 512x512 "
                 "failed")
    texts = plain_texts(jk)
    check("plain: JK model dump, PACK16, load state, tex failure",
          any("creation models were dropped" in t
              and "18.9 MB" in t for t in texts)
          and any("packed to 16-bit" in t and "17 pictures" in t
                  for t in texts)
          and any("map load started" in t for t in texts)
          and any("texture failed to load" in t for t in texts),
          " / ".join(texts))

    # -- Jak, synthetic: boot, census, link receipts, play
    jak = wplain.PlainTranslator()
    jak.feed_line("BOOT begin (DiskBoot ladder: KERNEL -> GAME "
                  "-> play -> title-start)")
    jak.feed_line("GK init ee=0x8167000 size=58720256 syms=4789 "
                  "funcs=4370 types=527 statics=604796 "
                  "fixups=20929")
    jak.feed_line("DGO verdict TIT.DGO objs=15 linked=13 "
                  "partial=0 code=2 bytes=1325888 fixups=7100 "
                  "sym=0 typ=0 miss=0 intern_sym=0 intern_typ=0")
    jak.feed_line("[STATE ERROR] inherit-state got a null "
                  "parent state. Child is 28120")
    jak.feed_line("PLAY returned 0x0")
    texts = plain_texts(jak)
    check("plain: Jak boot, GK census, DGO link, state error, "
          "play return",
          any(t.startswith("Boot started") for t in texts)
          and any("4,370 functions" in t for t in texts)
          and any(t.startswith("TIT data linked: 13 of 15")
                  and "none missing" in t for t in texts)
          and any("state error" in t for t in texts)
          and any("(play) ran to the end" in t for t in texts),
          " / ".join(texts))

    # -- the B45 replay (acceptance). Skipped, not failed, when
    # the session files are not on this machine (the shipped app
    # runs on Nate's PC; the captures live in the workspace).
    _b45_dir = os.path.join(os.path.dirname(
        os.path.abspath(__file__)), "..", "..", "user", "files")
    _b45_wit = os.path.join(_b45_dir, "build45-witness.log")
    _b45_eng = os.path.join(_b45_dir, "build45.log")
    if os.path.exists(_b45_wit) and os.path.exists(_b45_eng):
        with open(_b45_wit, encoding="utf-8",
                  errors="replace") as fh:
            spine = fh.read().splitlines()
        with open(_b45_eng, encoding="utf-8",
                  errors="replace") as fh:
            engine = fh.read().splitlines()
        _anchors = []
        for _line in engine:
            _m = _re.search(
                r"\b(?:BADPOS|BADIDX|HEAVY) #\d+.*\bframe=(\d+)",
                _line) or _re.search(
                    r"\bWDSTALL\b.*\bengframes=(\d+)", _line)
            if _m:
                _anchors.append((int(_m.group(1)), _line))
        _anchors.sort(key=lambda p: p[0])
        merged = []
        _ai = 0
        for _line in spine:
            merged.append(_line)
            _m = _re.search(r"\bengframes=(\d+)", _line)
            if _m and " W31 " in _line:
                _cur = int(_m.group(1))
                while _ai < len(_anchors) \
                        and _anchors[_ai][0] <= _cur:
                    merged.append(_anchors[_ai][1])
                    _ai += 1
        merged.extend(_line for _a, _line in _anchors[_ai:])
        # gameplay span for the playing-sentence snapshot
        _a = next(i for i, l in enumerate(merged)
                  if "newgame end" in l)
        _lbs = [i for i, l in enumerate(merged)
                if "stage=load-begin" in l]
        _b = _lbs[1]
        _snap_at = _a + int((_b - _a) * 0.75)
        b45 = wplain.PlainTranslator()
        playing_sentence = None
        for _i, _line in enumerate(merged):
            if _i == _snap_at:
                playing_sentence = b45.sentence()
            b45.feed_line(_line)
        texts = plain_texts(b45)

        def _idx(pred):
            for _i, _t in enumerate(texts):
                if pred(_t):
                    return _i
            return -1

        i_boot = _idx(lambda t: t.startswith("Started"))
        i_load1 = _idx(lambda t: t == "Loading Hatshepsut...")
        i_loaded = _idx(lambda t: t.startswith(
            "Hatshepsut loaded in 2:19"))
        i_bad = _idx(lambda t: t.startswith(
            "768 bad draws were caught"))
        i_load2 = _idx(lambda t: t == "Loading level 2...")
        i_crawl = _idx(lambda t: "load is crawling" in t)
        i_stall = _idx(lambda t: "effectively stalled" in t)
        check("plain replay B45: the beats land in order",
              0 <= i_boot < i_load1 < i_loaded < i_bad < i_load2
              < i_crawl < i_stall,
              "boot=%d load1=%d loaded=%d bad=%d load2=%d "
              "crawl=%d stall=%d"
              % (i_boot, i_load1, i_loaded, i_bad, i_load2,
                 i_crawl, i_stall))
        check("plain replay B45: load 1 calls out its brushes",
              i_loaded >= 0
              and "brushes took 29 s" in texts[i_loaded],
              texts[i_loaded] if i_loaded >= 0 else "missing")
        check("plain replay B45: 768 bad draws, all one kind",
              i_bad >= 0 and "all one kind" in texts[i_bad],
              texts[i_bad] if i_bad >= 0 else "missing")
        check("plain replay B45: the crawl names the 51 s item",
              i_crawl >= 0 and "brushes at 74%" in texts[i_crawl]
              and "one item took 51 s" in texts[i_crawl],
              texts[i_crawl] if i_crawl >= 0 else "missing")
        check("plain replay B45: mid-play reads as playing, "
              "with an fps",
              playing_sentence is not None
              and playing_sentence.startswith(
                  "Playing Hatshepsut -- about ")
              and "fps" in playing_sentence,
              playing_sentence or "missing")
        final_sentence = b45.sentence()
        check("plain replay B45: the final sentence is the "
              "stalled load",
              final_sentence.startswith(
                  "Stalled -- loading level 2")
              and "78%" in final_sentence,
              final_sentence)
        print("--- B45 replay, plain view ---")
        for _rel, _t in b45.events:
            print("[%s] %s" % (wplain.fmt_clock(_rel), _t))
        print("playing (75%% through the level): %s"
              % playing_sentence)
        print("final sentence: %s" % final_sentence)
        print("--- end B45 replay ---")
    else:
        print("SKIP plain replay B45 (session files not on "
              "this machine)")

    # ---------------------------------------------------------------
    # Part 9: the v4 polish surfaces -- settings schema, theme,
    # tooltips, help, dialogs, sound volume -- plus the bounded-
    # queue / bounded-assembler robustness regressions. All
    # headless: no Tk root is created (wui is never imported) and
    # the real settings.json beside the app is only ever READ for
    # a byte comparison -- every settings write below happens
    # with SETTINGS_PATH pointed at a temp file, restored after.
    # ---------------------------------------------------------------
    import hashlib as _hashlib
    import json as _json

    import wdialogs
    import whelp
    import wsound as _wsound
    import wtheme
    import wtooltip

    _real_settings_path = wsettings.SETTINGS_PATH
    _real_settings_bytes = None
    if os.path.exists(_real_settings_path):
        with open(_real_settings_path, "rb") as _fh:
            _real_settings_bytes = _fh.read()
    _settings_dir = tempfile.mkdtemp(prefix="witness3-settings-")
    _tmp_settings = os.path.join(_settings_dir, "settings.json")
    try:
        wsettings.SETTINGS_PATH = _tmp_settings

        # (a) a missing file loads the factory defaults, all 20
        _loaded = wsettings.load()
        check("settings: defaults load is the full 20 keys",
              len(wsettings.DEFAULTS) == 20
              and len(_loaded) == 20
              and _loaded == dict(wsettings.DEFAULTS))

        # (b) an old-format file (only the original 10 keys, some
        # customised) keeps its customs; the 5 newer keys default
        _old_format = {
            "port": 41234,
            "bind": "",
            "outdir": _settings_dir,
            "beep_on_park": False,
            "flash_on_park": True,
            "sound_cues": False,
            "sound_volume": "low",
            "geometry": "800x600+10+10",
            "tray_icon": False,
            "start_minimized": True,
        }
        with open(_tmp_settings, "w", encoding="utf-8") as _fh:
            _json.dump(_old_format, _fh)
        _merged = wsettings.load()
        check("settings: old 10-key file keeps customs, "
              "new keys default",
              _merged["port"] == 41234
              and _merged["beep_on_park"] is False
              and _merged["sound_cues"] is False
              and _merged["sound_volume"] == "low"
              and _merged["geometry"] == "800x600+10+10"
              and _merged["tray_icon"] is False
              and _merged["start_minimized"] is True
              and all(_merged[_k] == wsettings.DEFAULTS[_k]
                      for _k in ("show_feed", "show_plain", "theme",
                                 "text_size", "packet_autosave",
                                 "capture_last_ip", "capture_port",
                                 "capture_autoconnect", "capture_size",
                                 "capture_obs")))

        # (c) corrupt JSON falls back to the defaults wholesale
        with open(_tmp_settings, "w", encoding="utf-8") as _fh:
            _fh.write("{ this is not json")
        check("settings: corrupt JSON loads the defaults",
              wsettings.load() == dict(wsettings.DEFAULTS))

        # (d) wrong-type / out-of-range / unknown-choice values
        # fall back per-key; valid customs in the same file survive
        with open(_tmp_settings, "w", encoding="utf-8") as _fh:
            _json.dump({
                "port": 70000,              # out of range
                "theme": "purple",          # not a choice
                "sound_volume": "loud",     # not a choice
                "text_size": "huge",        # not a choice
                "beep_on_park": "yes",      # word, not a bool
                "show_plain": 1,            # int, not a bool
                "sound_cues": False,        # valid custom
                "geometry": "900x700+5+5",  # valid custom
                "bind": "127.0.0.1",        # valid custom
            }, _fh)
        _cleaned = wsettings.load()
        check("settings: bad values fall back per-key, "
              "valid customs survive",
              _cleaned["port"] == wsettings.DEFAULTS["port"]
              and _cleaned["theme"] == wsettings.DEFAULTS["theme"]
              and _cleaned["sound_volume"]
              == wsettings.DEFAULTS["sound_volume"]
              and _cleaned["text_size"]
              == wsettings.DEFAULTS["text_size"]
              and _cleaned["beep_on_park"]
              == wsettings.DEFAULTS["beep_on_park"]
              and _cleaned["show_plain"]
              == wsettings.DEFAULTS["show_plain"]
              and _cleaned["sound_cues"] is False
              and _cleaned["geometry"] == "900x700+5+5"
              and _cleaned["bind"] == "127.0.0.1",
              "cleaned=%r" % (_cleaned,))
        with open(_tmp_settings, "w", encoding="utf-8") as _fh:
            _json.dump({"port": True}, _fh)   # bool is not a port
        _bool_port = wsettings.load()["port"]
        with open(_tmp_settings, "w", encoding="utf-8") as _fh:
            _json.dump({"port": "39731"}, _fh)  # text is not a port
        check("settings: bool / text ports fall back too",
              _bool_port == wsettings.DEFAULTS["port"]
              and wsettings.load()["port"]
              == wsettings.DEFAULTS["port"])

        # (e) show_plain=False round-trips save -> load (the key
        # save() used to drop silently before it was declared)
        _custom = dict(wsettings.DEFAULTS)
        _custom["show_plain"] = False
        _saved = wsettings.save(_custom)
        with open(_tmp_settings, encoding="utf-8") as _fh:
            _on_disk = _json.load(_fh)
        check("settings: show_plain=False round-trips save->load",
              _saved["show_plain"] is False
              and _on_disk.get("show_plain") is False
              and wsettings.load()["show_plain"] is False)

        # (f) reset_defaults() returns the factory values AND
        # persists them over whatever the file currently holds
        _reset = wsettings.reset_defaults()
        with open(_tmp_settings, encoding="utf-8") as _fh:
            _on_disk = _json.load(_fh)
        check("settings: reset_defaults returns + persists factory",
              _reset == dict(wsettings.DEFAULTS)
              and _on_disk == dict(wsettings.DEFAULTS)
              and wsettings.load() == dict(wsettings.DEFAULTS))

        # (g) SETTING_INFO is exactly the schema of DEFAULTS:
        # every key described, every entry fully shaped, choices
        # present if and only if the kind is "choice"
        _info = wsettings.SETTING_INFO
        check("settings: SETTING_INFO covers exactly the "
              "DEFAULTS keys",
              set(_info) == set(wsettings.DEFAULTS)
              and len(_info) == len(wsettings.DEFAULTS))
        check("settings: every SETTING_INFO entry is fully shaped, "
              "choices iff kind == choice",
              all(isinstance(_e.get("label"), str) and _e["label"]
                  and isinstance(_e.get("description"), str)
                  and _e["description"]
                  and _e.get("kind") in ("bool", "int", "text",
                                         "path", "choice")
                  and isinstance(_e.get("section"), str)
                  and _e["section"]
                  and ((_e.get("choices") is not None
                        and len(_e["choices"]) > 0)
                       == (_e["kind"] == "choice"))
                  for _e in _info.values()))
    finally:
        wsettings.SETTINGS_PATH = _real_settings_path
    check("settings: the real settings.json was left byte-identical",
          _real_settings_bytes is None
          or (os.path.exists(_real_settings_path)
              and _hashlib.sha256(
                  open(_real_settings_path, "rb").read()).hexdigest()
              == _hashlib.sha256(_real_settings_bytes).hexdigest()))

    # -- theme -----------------------------------------------------
    _required_tokens = (
        "name", "bg", "surface", "surface2", "ink", "dim", "border",
        "accent", "accent_fill", "accent_ink", "feed_bg", "feed_fg",
        "sel_bg", "sel_fg", "good", "warn", "bad", "info", "states")
    check("theme: both palettes carry every required token",
          all(_k in wtheme.DARK and _k in wtheme.LIGHT
              for _k in _required_tokens)
          and set(wtheme.DARK) == set(wtheme.LIGHT))
    _six_states = (wcore.WORKING, wcore.LOADING, wcore.STALE,
                   wcore.CRASHED, wcore.DISCONNECTED, wcore.IDLE)
    check("theme: states table covers wcore's six states, "
          "each a (bg, fg, glyph) triple with a glyph",
          all(set(_pal["states"]) == set(_six_states)
              and all(isinstance(_e, tuple) and len(_e) == 3
                      and all(isinstance(_x, str) and _x
                              for _x in _e)
                      for _e in _pal["states"].values())
              for _pal in (wtheme.DARK, wtheme.LIGHT))
          and wtheme.STATE_TABLE is wtheme.DARK["states"])
    check("theme: every CONTRAST_REPORT pair clears 4.5:1 "
          "in both palettes",
          set(wtheme.CONTRAST_REPORT) == {"dark", "light"}
          and all(_rep and all(_v >= 4.5 for _v in _rep.values())
                  for _rep in wtheme.CONTRAST_REPORT.values()),
          "report=%r" % (wtheme.CONTRAST_REPORT,))
    _fonts_1 = wtheme.fonts(1.0)
    _fonts_14 = wtheme.fonts(1.4)
    check("theme: fonts hold the 9pt floor at scale 1.0",
          _fonts_1["small"][1] >= 9)
    check("theme: fonts(1.4) is strictly larger than fonts(1.0)",
          all(_fonts_14[_k][1] > _fonts_1[_k][1]
              for _k in ("base", "plain_sentence", "state_word")),
          "1.0=%r 1.4=%r" % (
              {k: _fonts_1[k] for k in ("base", "plain_sentence",
                                        "state_word")},
              {k: _fonts_14[k] for k in ("base", "plain_sentence",
                                         "state_word")}))
    check("theme: get_palette resolves names and None",
          wtheme.get_palette("light") is wtheme.LIGHT
          and wtheme.get_palette("dark") is wtheme.DARK
          and wtheme.get_palette(None) is wtheme.DEFAULT_PALETTE)

    # -- tooltips + help --------------------------------------------
    check("tooltips: REGISTRY has >= 29 real explanations",
          len(wtooltip.REGISTRY) >= 29
          and all(isinstance(_v, str) and len(_v) >= 20
                  for _v in wtooltip.REGISTRY.values()),
          "entries=%d" % len(wtooltip.REGISTRY))
    check("tooltips: tip() answers known names, \"\" for unknown",
          wtooltip.tip("packet_btn")
          == wtooltip.REGISTRY["packet_btn"]
          and wtooltip.tip("packet_btn") != ""
          and wtooltip.tip("no-such-control-xyz") == "")
    check("help: >= 10 sections, every title and body non-empty",
          len(whelp.HELP_SECTIONS) >= 10
          and all(isinstance(_t, str) and _t
                  and isinstance(_b, str) and _b
                  for _t, _b in whelp.HELP_SECTIONS),
          "sections=%d" % len(whelp.HELP_SECTIONS))
    _states_body = next(
        (_b for _t, _b in whelp.HELP_SECTIONS
         if "state words" in _t.lower()), "")
    check("help: the states section names all five state words",
          all(_w in _states_body for _w in (
              "WORKING", "LOADING", "WITNESS STALE", "CRASHED",
              "DISCONNECTED")))
    _about_body = next(
        (_b for _t, _b in whelp.HELP_SECTIONS
         if _t.startswith("About")), "")
    check("help: the About body carries the {VERSION} token",
          "{VERSION}" in _about_body)
    check("help: SHORTCUTS mirrors the documented set",
          [k for k, _d in whelp.SHORTCUTS]
          == ["F5", "Ctrl+F", "Ctrl+1", "Ctrl+2", "Ctrl+3",
              "Ctrl+4", "Ctrl+5", "Ctrl+6", "Esc"]
          and all(isinstance(_d, str) and _d
                  for _k, _d in whelp.SHORTCUTS))

    # -- dialogs ------------------------------------------------------
    check("dialogs: module imports headless, helpers are callable",
          all(callable(getattr(wdialogs, _n, None))
              for _n in ("show_error", "show_info", "confirm",
                         "empty_state")))

    # -- sound volume ---------------------------------------------------
    # A recorder stands in for winsound (absent off Windows, so
    # the cues are no-ops there until patched in). The beeps run
    # on daemon threads, but the recorder's Beep returns at once,
    # so _wait_until sees the full shape within milliseconds.
    class _FakeWinSound(object):
        def __init__(self):
            self.beeps = []

        def Beep(self, freq, ms):
            self.beeps.append((freq, ms))

    _fake_ws = _FakeWinSound()
    _saved_winsound = _wsound.winsound
    _saved_enabled = _wsound.enabled
    _saved_volume = _wsound.volume
    _shapes = {}
    try:
        _wsound.winsound = _fake_ws
        _wsound.enabled = True
        for _level, _count in (("low", 1), ("medium", 2),
                               ("high", 4)):
            _wsound.volume = _level
            _fake_ws.beeps = []
            _wsound.cue_crashed()
            _wait_until(lambda _n=_count: len(_fake_ws.beeps) >= _n,
                        timeout=2.0)
            _shapes[_level] = list(_fake_ws.beeps)
        check("sound: low is a single, shorter cue than medium",
              len(_shapes.get("low", [])) == 1
              and len(_shapes.get("medium", [])) == 2
              and sum(_ms for _f, _ms in _shapes["low"])
              < sum(_ms for _f, _ms in _shapes["medium"]),
              "shapes=%r" % (_shapes,))
        check("sound: high repeats the medium cue, longer",
              len(_shapes.get("high", [])) == 4
              and _shapes["high"][:2] == _shapes["medium"]
              and sum(_ms for _f, _ms in _shapes["high"])
              > sum(_ms for _f, _ms in _shapes["medium"]))
        _wsound.volume = "deafening"     # an unknown value
        _fake_ws.beeps = []
        _unknown_ok = True
        try:
            _wsound.cue_crashed()
            _wait_until(lambda: len(_fake_ws.beeps) >= 2,
                        timeout=2.0)
        except Exception:
            _unknown_ok = False
        check("sound: an unknown volume falls back, never raises",
              _unknown_ok
              and list(_fake_ws.beeps) == _shapes["medium"],
              "beeps=%r" % (_fake_ws.beeps,))
    finally:
        _wsound.winsound = _saved_winsound
        _wsound.enabled = _saved_enabled
        _wsound.volume = _saved_volume

    # -- robustness regressions ---------------------------------------
    # (p) the events queue is bounded: line events fed past the
    # cap with nobody draining are shed (and counted), never
    # queued without limit behind a stalled UI.
    _qdir = tempfile.mkdtemp(prefix="witness3-queue-")
    _qcore = wcore.WitnessCore(outdir=_qdir, port=0)
    try:
        _overflow = 256
        for _i in range(wcore.EVENTS_MAX + _overflow):
            _qcore._emit(("line", "SAM/99", "overflow probe"),
                         droppable=True)
        check("robustness: events queue stays bounded, "
              "shed line events are counted",
              _qcore.events.qsize() <= wcore.EVENTS_MAX
              and _qcore.events_dropped > 0,
              "qsize=%d dropped=%d cap=%d"
              % (_qcore.events.qsize(), _qcore.events_dropped,
                 wcore.EVENTS_MAX))
    finally:
        _qcore.close()

    # (q) the frame assembler's pending table is capped: distinct
    # headers past the cap are refused, not allocated.
    _asm = wcore.FrameAssembler()
    _accepted = 0
    for _i in range(wcore.FRAME_MAX_PENDING + 5):
        if _asm.feed_header(
                "SAM/99",
                {"frame": str(_i + 1), "w": "4", "h": "3",
                 "fmt": "RGB565", "bytes": "24", "chunks": "1",
                 "t": "1"},
                1000.0):
            _accepted += 1
    check("robustness: frame pending table capped at "
          "FRAME_MAX_PENDING",
          len(_asm.pending) <= wcore.FRAME_MAX_PENDING
          and len(_asm.pending) == wcore.FRAME_MAX_PENDING
          and _accepted == wcore.FRAME_MAX_PENDING,
          "pending=%d accepted=%d cap=%d"
          % (len(_asm.pending), _accepted,
             wcore.FRAME_MAX_PENDING))

    # Part 10: the 3DS CAPTURE screen (headless; own module)
    import wselftest_capture
    wselftest_capture.run(
        check, lambda name, why: print("SKIP %s (%s)" % (name, why)))

    failed = [n for n, ok in results if not ok]
    print("SELFTEST %s (%d/%d checks)"
          % ("PASS" if not failed else "FAIL",
             len(results) - len(failed), len(results)))
    if failed:
        print("failed: %s" % "; ".join(failed))
    return 0 if not failed else 1
