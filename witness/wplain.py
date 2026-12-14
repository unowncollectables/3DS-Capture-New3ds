"""THE WITNESS -- the plain-English layer.

Nate's request (Dec 8, 2026): "a more human readable log would be
awesome for the witness, or like a simple area that roughly
translates what its doing in real time." The raw feed stays the
evidence; this module is the translation. It consumes the same
lines the receiver files (any game's stream, plus the engine-log
families that ride the Ghost Packet) and maintains two things per
tag:

  * ONE current sentence -- "Playing Hatshepsut -- about 20 fps,
    running fine" -- recomputed from tracked state, and
  * a short event feed in plain words -- loads starting and
    finishing with durations, bad draws caught with a running
    count, census fires, memory warnings, stalls -- each stamped
    with the session time.

Translation is a data-driven rule table: each rule names the
games it applies to, a regex over the line, and the handler that
updates state / emits an event. Unknown lines are simply not
translated (they stay in the raw feed, one toggle away). The
parser is defensive in the house style: a malformed line degrades
to no translation, never an exception.

No Tkinter here: the module imports and runs headless, which is
what the selftest's B45 replay drives.
"""

import re

import wcore

# ------------------------------------------------------------------
# Small formatting helpers
# ------------------------------------------------------------------


def fmt_clock(rel_s):
    """Session seconds -> '12:34' (or '0:07')."""
    if rel_s is None:
        return "--:--"
    rel_s = max(0, int(rel_s))
    return "%d:%02d" % (rel_s // 60, rel_s % 60)


def fmt_dur_s(seconds):
    """A duration in words: '45 s', '2:19', '26 min'."""
    if seconds is None:
        return "?"
    seconds = float(seconds)
    if seconds < 60:
        return "%d s" % int(seconds)
    if seconds < 600:
        return "%d:%02d" % (int(seconds) // 60, int(seconds) % 60)
    return "%d min" % int(seconds // 60)


def fmt_mb(nbytes):
    """Bytes -> '19.8 MB' / '512 KB'."""
    try:
        nbytes = float(nbytes)
    except (TypeError, ValueError):
        return "?"
    if nbytes >= 1024 * 1024:
        return "%.1f MB" % (nbytes / (1024.0 * 1024.0))
    if nbytes >= 1024:
        return "%d KB" % int(nbytes / 1024)
    return "%d B" % int(nbytes)


def level_name_from_path(path):
    """'Levels/01_Hatshepsut.wld' -> 'Hatshepsut'."""
    base = (path or "").replace("\\", "/").rsplit("/", 1)[-1]
    if "." in base:
        base = base.rsplit(".", 1)[0]
    base = re.sub(r"^\d+[_-]", "", base)
    return base.replace("_", " ").strip() or "the level"


# Sam's W31LIVE loaddesc tokens -> the plain stage word.
_LOAD_DESC = {
    "loading_world_textures": "textures",
    "loading_brushes": "brushes",
    "loading_models": "models",
    "loading_entities": "entities",
    "creating_entities": "entities",
    "precaching": "precache",
    "preparing_world": "the world",
    "starting_session": "the session",
}

# Sam's W31LOAD stage names -> plain words, for the slowest-stage
# callout when a load finishes. Only real work stages are
# candidates: state-done's 72 s in B45 is mostly sync/wait, and
# calling it out would bury the stage that did the work (brushes,
# 29 s -- the one Nate's verdict names).
_LOAD_STAGE = {
    "preload-brushes": "brushes",
    "preload-textures": "textures",
    "entities-created": "entities",
    "load-begin": "the world read",
}

_BAD_KIND = {
    "BADPOS": "bad positions",
    "BADIDX": "bad indices",
    "HEAVY": "oversized draws",
}


# ------------------------------------------------------------------
# The translator
# ------------------------------------------------------------------

class PlainTranslator(object):
    """One tag's plain-English view. Feed it raw lines in arrival
    order; read sentence() for the headline and drain_events()
    for the feed."""

    # a load whose progress has not moved for this long (console
    # time) is reported frozen; shorter flat stretches are just
    # slow stages (Sam's state-done stage alone runs 72 s)
    FREEZE_AFTER_MS = 180000
    # one load item at/above this is called out by name
    SLOW_ITEM_MS = 10000

    def __init__(self, game=None):
        self.game = game            # 'SAM' / 'JK' / 'JAK' / None
        self.link_state = None      # UI hook: wcore display state
        self.events = []            # [(rel_s, text)] everything
        self._pending = []          # events not yet drained
        # clock: console ms from the W31 family; rel seconds are
        # measured from the first clocked line
        self._t0 = None
        self._now_ms = None
        # session state
        self.booted = False
        self.banner = None
        self.ended = False
        self.at_menu = False
        self.level = None           # current level's plain name
        # load state
        self.load = None            # dict while a load is open
        self._load_count = 0
        # play state: (t_ms, engframes) points for the fps read
        self._fps_points = []
        self._eng = None            # latest engine frame counter
        self._draws = None
        # progress signature for the freeze read
        self._sig = None
        self._sig_t = None          # console ms of last sig change
        self._frozen = False
        # Sam diagnostic families
        self.bad = {}               # kind -> {count, sigs:set}
        self._bad_reported = {}     # kind -> last reported count
        self._bad_flushed = 0       # total at last summary flush
        self.census_fires = 0
        self.firstbegin_fires = 0
        self.memfail_fires = 0
        self._mem_warned = False
        self.lin_free_kb = None
        self._stall_reported_ms = None  # deepest WDSTALL reported
        # JK families
        self.texinit_failed = 0
        self._texinit_reported = 0
        self.jk_state = None
        self.jk_map = None
        self._bspslot_seen = False
        # Jak families
        self.jak_linked_files = 0
        self.state_errors = 0
        self._state_err_reported = 0
        self.play_returned = False
        self.gk_seen = False

    # -- plumbing ---------------------------------------------------

    def _rel(self):
        if self._t0 is None or self._now_ms is None:
            return 0.0
        return max(0.0, (self._now_ms - self._t0) / 1000.0)

    def _emit(self, text):
        ev = (self._rel(), text)
        self.events.append(ev)
        self._pending.append(ev)

    def drain_events(self):
        out = self._pending
        self._pending = []
        return out

    def note_link(self, state):
        """The UI's view of the stream (wcore display states).
        Only DISCONNECTED overrides the sentence; the translator's
        own freeze read covers the rest."""
        self.link_state = state

    # -- entry point --------------------------------------------------

    def feed_line(self, line):
        """Consume one raw line; returns the new plain events."""
        before = len(self._pending)
        try:
            self._feed(line or "")
        except Exception:
            # a weird line costs its translation, never the stream
            pass
        return self._pending[before:]

    def feed_lines(self, lines):
        for line in lines:
            self.feed_line(line)

    def _feed(self, line):
        line = line.strip()
        if not line:
            return
        record = line
        m = wcore.TAG_RE.match(line)
        if m:
            if self.game is None:
                self.game = m.group(1).upper()
            record = line[m.end():]
        keyword, fields = wcore.parse_record(record)
        # clock first: W31-family t= is the session clock. (Engine
        # lines carry their own t= fields on other clocks -- Sam's
        # PHASE t= is negative garbage -- so only the witness
        # family's clock is trusted.)
        if keyword in ("W31", "W31LIVE", "W31HEAD", "W31END",
                       "W31RING"):
            t = wcore.as_int(fields.get("t"))
            if t is not None:
                if self._t0 is None:
                    self._t0 = t
                self._now_ms = t
        for rule_games, pattern, handler in _RULES:
            if rule_games is not None and self.game is not None \
                    and self.game not in rule_games:
                continue
            match = pattern.search(record)
            if match:
                handler(self, match, keyword, fields, record)
                if self.game is None and rule_games:
                    self.game = sorted(rule_games)[0]
                break
        if keyword in ("W31", "W31LIVE"):
            self._track_progress(keyword, fields)

    # -- shared state tracking ----------------------------------------

    def _track_progress(self, keyword, fields):
        """Engine counters from samples: fps points + the freeze
        signature. W31 carries engframes/draws; W31LIVE mirrors
        them as raweng/rawdraws and adds the load counters."""
        eng = draws = None
        if keyword == "W31":
            eng = wcore.as_int(fields.get("engframes"))
            draws = wcore.as_int(fields.get("draws"))
        else:
            eng = wcore.as_int(fields.get("raweng"))
            draws = wcore.as_int(fields.get("rawdraws"))
        if eng is not None:
            self._eng = eng
            if self._now_ms is not None:
                self._fps_points.append((self._now_ms, eng))
                cutoff = self._now_ms - 120000
                self._fps_points = [
                    p for p in self._fps_points if p[0] >= cutoff]
        if draws is not None:
            self._draws = draws
        if keyword == "W31LIVE":
            self._track_live(fields)
        sig = (self._eng, self._draws,
               self.load["pct_mille"] if self.load else None,
               self.load["done"] if self.load else None)
        if sig != self._sig:
            self._sig = sig
            self._sig_t = self._now_ms
            if self._frozen:
                self._frozen = False
        elif self._sig_t is not None and self._now_ms is not None \
                and not self.ended \
                and self._now_ms - self._sig_t >= self.FREEZE_AFTER_MS:
            if not self._frozen:
                self._frozen = True
                self._emit(self._frozen_text())

    def _track_live(self, fields):
        """W31LIVE load facts, read tolerantly straight from the
        fields (B45's loads run with loadvalid=0 and meaningful
        desc/pct, so wcore.parse_live's validity gate -- built
        for episode accounting -- would drop exactly what the
        plain layer needs).

        The heartbeat never OPENS a load here: Sam's counters go
        stale in place (all through B45's gameplay loaddesc sits
        at starting_session with loadpct=1000), so only the
        W31LOAD bracket lines open and close loads; the heartbeat
        fills in the open load's stage, progress and pace."""
        if self.load is None:
            return
        desc = fields.get("loaddesc")
        if desc in ("-", "", None, "starting_session"):
            desc = None
        pct = wcore.as_int(fields.get("loadpct"))
        if pct is not None and pct < 0:
            pct = None
        done = wcore.as_int(fields.get("loaddone"))
        total = wcore.as_int(fields.get("loadtotal"))
        if done is not None and done < 0:
            done = None
        tkmax = wcore.as_int(fields.get("tkmax"))
        if desc is not None:
            self.load["stage"] = _LOAD_DESC.get(
                desc, desc.replace("_", " "))
        if pct is not None:
            self.load["pct_mille"] = pct
            if self._now_ms is not None:
                self.load["pct_points"].append((self._now_ms, pct))
        if done is not None:
            self.load["done"] = done
        if total is not None:
            self.load["total"] = total
        if tkmax is not None and tkmax > (self.load["tkmax_seen"]
                                          or 0):
            self.load["tkmax_seen"] = tkmax
        self._load_pace()

    def _load_pace(self):
        """The crawl / stall reads for an open load, from its
        progress points. Medians over short slices, so one stray
        sample (B45 throws a lone loadpct=1000 into the middle of
        the crawl) cannot poison the gain."""
        load = self.load
        if load is None or self._now_ms is None \
                or load["start_ms"] is None:
            return
        age_ms = self._now_ms - load["start_ms"]
        pts = load["pct_points"]
        if not pts:
            return

        def median_pct(lo_ms, hi_ms):
            vals = sorted(p for t, p in pts if lo_ms <= t <= hi_ms)
            if not vals:
                return None
            return vals[len(vals) // 2]

        now = self._now_ms
        cur = median_pct(now - 30000, now)
        if cur is None or cur >= 1000:
            return
        if not load["slow_warned"] and age_ms >= 180000:
            then = median_pct(now - 150000, now - 90000)
            if then is not None and cur - then <= 20:
                load["slow_warned"] = True
                text = ("The load is crawling -- %s at %d%%, "
                        "barely moving"
                        % (load["stage"] or "the load", cur // 10))
                if load["tkmax_seen"] is not None \
                        and load["tkmax_seen"] >= self.SLOW_ITEM_MS:
                    text += " (one item took %s)" % fmt_dur_s(
                        load["tkmax_seen"] / 1000.0)
                self._emit(text + ".")
        if load["slow_warned"] and not load["stalled"] \
                and age_ms >= 600000:
            then = median_pct(now - 630000, now - 570000)
            if then is not None and cur - then <= 50:
                load["stalled"] = True
                self._emit(
                    "The load has effectively stalled -- %s at "
                    "%d%% after %s of loading."
                    % (load["name"], cur // 10,
                       fmt_dur_s(age_ms / 1000.0)))

    def _fps(self):
        """Frames per second, read for stability: the median of
        ~10 s bucket rates over the retained sample span. A raw
        end-to-end rate whipsaws on this stream (B45's sampler
        counter reads 1 fps through the intro cutscene, 68 in a
        light stretch, 15 in the heavy tail -- all true, none of
        them the game's typical rate); the median bucket is the
        honest glanceable number. Buckets with no frame advance
        are excluded while any bucket advanced -- a parked
        engine is the freeze read's job, not this one's."""
        pts = self._fps_points
        if len(pts) < 2:
            return None
        rates = []
        b_t, b_e = pts[0]
        for t, e in pts[1:]:
            if t - b_t >= 10000:
                dt = (t - b_t) / 1000.0
                if dt > 0 and e > b_e:
                    rates.append((e - b_e) / dt)
                b_t, b_e = t, e
        if not rates:
            # shorter than one bucket: fall back to the raw rate
            (t1, e1), (t2, e2) = pts[0], pts[-1]
            dt = (t2 - t1) / 1000.0
            if dt < 4.0 or e2 <= e1:
                return None
            return (e2 - e1) / dt
        rates.sort()
        return rates[len(rates) // 2]

    # -- load lifecycle (Sam) -----------------------------------------

    def _start_load(self, name):
        self._flush_bad("before the load")
        self._load_count += 1
        if name is None:
            name = "level %d" % self._load_count \
                if self._load_count > 1 else "the level"
        self.load = {
            "name": name, "stage": None, "pct_mille": None,
            "done": None, "total": None, "slow_warned": False,
            "stalled": False, "tkmax_seen": None,
            "pct_points": [],      # (console ms, per-mille)
            "slowest": None,       # (plain stage, seconds)
            "start_ms": self._now_ms,
        }
        self.at_menu = False
        self._emit("Loading %s..." % name)

    def _finish_load(self, dur_ms):
        load = self.load
        if load is None:
            return
        self.load = None
        if dur_ms is None and load["start_ms"] is not None \
                and self._now_ms is not None:
            dur_ms = self._now_ms - load["start_ms"]
        text = "%s loaded in %s." % (
            load["name"][:1].upper() + load["name"][1:],
            fmt_dur_s((dur_ms or 0) / 1000.0))
        if load["slowest"] is not None:
            stage, secs = load["slowest"]
            if secs >= 10.0:
                text += " (%s took %s of it)" % (
                    stage, fmt_dur_s(secs))
        self._emit(text)
        if load["name"] not in ("the level",) \
                and not load["name"].startswith("level "):
            self.level = load["name"]
        elif load["name"].startswith("level "):
            self.level = load["name"]

    def _flush_bad(self, when):
        """Summarise the bad-draw catches of the span just ended,
        if the running total has not been reported yet."""
        total = sum(v["count"] for v in self.bad.values())
        if total and total != self._bad_flushed:
            kinds = [k for k, v in self.bad.items() if v["count"]]
            one = len(kinds) == 1 and \
                len(self.bad[kinds[0]]["sigs"]) <= 1
            text = "%d bad draws were caught and dropped %s" % (
                total, when)
            if one:
                text += " -- all one kind (%s)" % _BAD_KIND[kinds[0]]
            text += "."
            self._emit(text)
            self._bad_flushed = total

    def _frozen_text(self):
        if self.load is not None:
            bits = self.load["name"]
            if self.load["stage"]:
                bits += " (%s" % self.load["stage"]
                if self.load["pct_mille"] is not None:
                    bits += ", stuck at %d%%" % (
                        self.load["pct_mille"] // 10)
                bits += ")"
            return "Frozen -- loading %s stopped making progress." \
                % bits
        return "Frozen -- the engine stopped answering."

    # -- the sentence ---------------------------------------------------

    def sentence(self):
        """The one plain sentence for right now."""
        if self.link_state == "DISCONNECTED" and self.booted \
                and not self.ended:
            return ("No word from the console -- the stream "
                    "stopped. Last seen: %s"
                    % self._sentence_core(lower=True))
        return self._sentence_core()

    def _sentence_core(self, lower=False):
        if self.ended:
            text = "Finished -- the session ended."
        elif self._frozen:
            text = self._frozen_text()
            if self._sig_t is not None and self._now_ms is not None:
                ago = (self._now_ms - self._sig_t) / 1000.0
                if ago >= 60:
                    text = text[:-1] + " (%s ago)." % fmt_dur_s(ago)
        elif self.load is not None:
            load = self.load
            if load["stalled"]:
                text = "Stalled -- loading %s" % load["name"]
                if load["stage"]:
                    text += " (%s" % load["stage"]
                    if load["pct_mille"] is not None:
                        text += ", %d%%" % (load["pct_mille"] // 10)
                    text += ")"
                text += " is barely moving"
                if load["tkmax_seen"]:
                    text += " -- one item took %s" % fmt_dur_s(
                        load["tkmax_seen"] / 1000.0)
                text += "."
            else:
                text = "Loading %s" % load["name"]
                if load["stage"]:
                    text += " -- %s" % load["stage"]
                if load["pct_mille"] is not None:
                    text += ", %d%%" % (load["pct_mille"] // 10)
                if load["slow_warned"]:
                    text += ", running very slow"
                    if load["tkmax_seen"]:
                        text += " (one item took %s)" % fmt_dur_s(
                            load["tkmax_seen"] / 1000.0)
                text += "."
        elif self.play_returned:
            text = "The game's own play ran to the end and " \
                   "returned cleanly."
        elif self._eng is not None and self.level is not None:
            fps = self._fps()
            if fps is not None:
                shown = int(round(fps))
                if shown >= 40:
                    quality = "running smoothly"
                elif shown >= 15:
                    quality = "running fine"
                elif shown >= 8:
                    quality = "running slow"
                else:
                    quality = "running very slow"
                text = "Playing %s -- about %d fps, %s." % (
                    self.level, shown, quality)
            else:
                text = "Playing %s." % self.level
        elif self.game == "JAK" and self.jak_linked_files:
            text = ("Boot checks passed -- %d data files linked; "
                    "at the selector." % self.jak_linked_files)
        elif self.game == "JK" and self.jk_state == "LOADING":
            text = "Loading the map -- watch the bottom screen."
        elif self.game == "JK" and self.jk_state:
            text = "In the menus (%s)." % self.jk_state.lower()
        elif self.at_menu:
            text = "At the menu."
        elif self.booted:
            text = "Starting up..."
        else:
            text = "Waiting for the console..."
        if lower and text:
            text = text[:1].lower() + text[1:]
        return text


# ------------------------------------------------------------------
# Rule handlers. Each takes (translator, match, keyword, fields,
# record). They update state and emit events; the templates are
# the plain words Nate reads.
# ------------------------------------------------------------------

def _h_head(tr, m, keyword, fields, record):
    tr.booted = True
    # the banner is the rest of the line after build= (the field
    # parser would cut it at the first space)
    banner = m.group(1) if m.lastindex else None
    if banner:
        tr.banner = banner.strip()
    tr._emit("Started%s." % (" -- " + tr.banner if tr.banner
                             else ""))


def _h_end(tr, m, keyword, fields, record):
    tr._flush_bad("before the stream ended")
    tr.ended = True
    tr._emit("The console shut the stream down cleanly.")


def _h_sam_banner(tr, m, keyword, fields, record):
    if not tr.booted:
        tr.booted = True
        tr.banner = m.group(0)
        tr._emit("Started -- %s." % m.group(0))


def _h_load_newgame(tr, m, keyword, fields, record):
    """W31LOAD newgame begin/end: the begin line's what= trails
    the keyword; the end line's ok=/dur= ride the fields."""
    if " begin" in record:
        what = fields.get("what")
        tr._start_load(level_name_from_path(what) if what else None)
    else:
        if fields.get("ok") == "1":
            tr._finish_load(wcore.as_int(fields.get("dur")))
        else:
            tr.load = None
            tr._emit("The load failed.")


def _h_load_stage(tr, m, keyword, fields, record):
    stage = m.group(1)
    dt = wcore.as_int(fields.get("dt"))
    if stage == "menu":
        tr.at_menu = True
        return
    if stage == "load-begin":
        if tr.load is None:
            tr._start_load(None)
        return
    if tr.load is None:
        return
    plain = _LOAD_STAGE.get(stage)
    if plain and dt is not None:
        secs = dt / 1000.0
        if tr.load["slowest"] is None \
                or secs > tr.load["slowest"][1]:
            tr.load["slowest"] = (plain, secs)


def _h_bad_draw(tr, m, keyword, fields, record):
    kind = m.group(1)
    count = int(m.group(2))
    entry = tr.bad.setdefault(kind, {"count": 0, "sigs": set()})
    if count <= entry["count"]:
        return
    entry["count"] = count
    sig = tuple(fields.get(k) for k in
                ("vtx", "range", "idx", "tex", "dims"))
    entry["sigs"].add(sig)
    reported = tr._bad_reported.get(kind, 0)
    if reported == 0:
        tr._emit("A bad draw was caught and dropped (%s) -- the "
                 "game keeps running." % _BAD_KIND[kind])
        tr._bad_reported[kind] = count
    elif count >= reported * 4 and count - reported >= 100:
        tr._emit("Bad draws caught and dropped: %d so far (%s)."
                 % (count, _BAD_KIND[kind]))
        tr._bad_reported[kind] = count


def _h_census(tr, m, keyword, fields, record):
    tr.census_fires += 1
    dwell = wcore.as_int(fields.get("dwell"))
    if dwell:
        tr._emit("The engine paused for %s with work pending, "
                 "and the app inspected the graphics queue "
                 "(census fire %d)."
                 % (fmt_dur_s(dwell / 1000.0), tr.census_fires))
    else:
        tr._emit("The engine paused with work pending, and the "
                 "app inspected the graphics queue (census "
                 "fire %d)." % tr.census_fires)


def _h_heal_attempt(tr, m, keyword, fields, record):
    tr._emit("The app tried to unstick the graphics queue "
             "(attempt %s)." % m.group(1))


def _h_heal_result(tr, m, keyword, fields, record):
    if m.group(1) == m.group(2):
        tr._emit("The unstick didn't take -- the queue is still "
                 "stuck.")
    else:
        tr._emit("The queue moved again after the unstick.")


def _h_firstbegin(tr, m, keyword, fields, record):
    tr.firstbegin_fires += 1
    if tr.firstbegin_fires == 1:
        tr._emit("The first-frame wait fired -- the guard against "
                 "the old menu freeze is fighting.")


def _h_memfail(tr, m, keyword, fields, record):
    tr.memfail_fires += 1
    linfree = fields.get("linfree")
    if linfree:
        tr._emit("Memory ran out (MEMFAIL) -- %s was left."
                 % linfree)
    else:
        tr._emit("Memory ran out (MEMFAIL).")


def _h_mem(tr, m, keyword, fields, record):
    linfree = wcore.as_int(m.group(1))
    if linfree is not None:
        tr.lin_free_kb = linfree
        if linfree < 4096 and not tr._mem_warned:
            tr._mem_warned = True
            tr._emit("Memory is nearly full -- %s of fast memory "
                     "left." % fmt_mb(linfree * 1024))


def _h_wdstall(tr, m, keyword, fields, record):
    stall_ms = wcore.as_int(m.group(1))
    if stall_ms is None or stall_ms < 30000:
        return
    # one event per doubling of the stall (30 s, 60 s, 120 s...):
    # the watchdog prints every few seconds through a long park,
    # and the plain feed should narrate the deepening, not echo
    # the printer
    if stall_ms < (tr._stall_reported_ms or 30000) * 2 \
            and tr._stall_reported_ms:
        return
    tr._stall_reported_ms = stall_ms
    tr._emit("The engine stalled -- no new frame for %s."
             % fmt_dur_s(stall_ms / 1000.0))


def _h_phase(tr, m, keyword, fields, record):
    # PHASE windows are the engine log's own fps read; they only
    # feed the estimator when no witness samples have spoken
    wineng = int(m.group(1))
    winms = int(m.group(2))
    if winms > 0 and not tr._fps_points and tr._eng is None \
            and tr._now_ms is not None:
        tr._fps_points.append((tr._now_ms - winms, 0))
        tr._fps_points.append((tr._now_ms, wineng))


# -- JK handlers ----------------------------------------------------


def _h_modeldump(tr, m, keyword, fields, record):
    mapname = fields.get("map")
    freed = wcore.as_int(fields.get("freed"))
    if mapname:
        tr.jk_map = mapname
    if freed:
        tr._emit("Before the map load, the creation models were "
                 "dropped -- %s freed." % fmt_mb(freed))
    else:
        tr._emit("Before the map load, the creation models were "
                 "dropped.")


def _h_bspslot(tr, m, keyword, fields, record):
    if tr._bspslot_seen:
        return
    tr._bspslot_seen = True
    size = None
    for tok in re.findall(r"\d{6,}", record):
        v = int(tok)
        if 1024 * 1024 <= v <= 512 * 1024 * 1024:
            size = v
            break
    if size:
        tr._emit("The map container was reserved (%s)."
                 % fmt_mb(size))
    else:
        tr._emit("The map container was reserved.")


def _h_pack16(tr, m, keyword, fields, record):
    rgb565 = int(m.group(1))
    rgba4 = int(m.group(2))
    saved = int(m.group(3))
    tr._emit("Menu pictures packed to 16-bit -- %s of video "
             "memory saved (%d pictures)."
             % (fmt_mb(saved), rgb565 + rgba4))


def _h_jkbtm(tr, m, keyword, fields, record):
    state = m.group(1)
    if state != tr.jk_state:
        tr.jk_state = state
        if state == "LOADING":
            tr._emit("The map load started -- the bottom screen "
                     "shows the live counter.")


def _h_texinit(tr, m, keyword, fields, record):
    tr.texinit_failed += 1
    n = tr.texinit_failed
    if tr._texinit_reported == 0:
        tr._emit("A texture failed to load -- it will draw "
                 "white.")
        tr._texinit_reported = n
    elif n >= tr._texinit_reported * 4 and n - tr._texinit_reported \
            >= 25:
        tr._emit("Textures failed to load: %d so far." % n)
        tr._texinit_reported = n


def _h_syserror(tr, m, keyword, fields, record):
    tr.ended = True
    tr._emit("The engine quit with an error (Sys_Error): %s"
             % (m.group(1) or "see the raw log."))


# -- Jak handlers ---------------------------------------------------


def _h_jak_boot(tr, m, keyword, fields, record):
    if not tr.booted:
        tr.booted = True
        tr._emit("Boot started -- kernel, then game, then title.")


def _h_jak_gk(tr, m, keyword, fields, record):
    tr.gk_seen = True
    tr._emit("The game code is in -- %s functions, %s types, "
             "%s symbols." % ("{:,}".format(int(m.group(2))),
                              "{:,}".format(int(m.group(3))),
                              "{:,}".format(int(m.group(1)))))


def _h_jak_dgo(tr, m, keyword, fields, record):
    tr.jak_linked_files += 1
    miss = int(m.group(5))
    text = "%s data linked: %s of %s objects, %s fixups" % (
        m.group(1), m.group(3), m.group(2),
        "{:,}".format(int(m.group(4))))
    text += ", none missing." if miss == 0 else \
        ", %d missing." % miss
    tr._emit(text)


def _h_jak_state_error(tr, m, keyword, fields, record):
    tr.state_errors += 1
    n = tr.state_errors
    if tr._state_err_reported == 0:
        tr._emit("A state error: an object got no parent state "
                 "(a known wart).")
        tr._state_err_reported = n
    elif n >= tr._state_err_reported * 4:
        tr._emit("State errors: %d so far (the null-parent "
                 "wart)." % n)
        tr._state_err_reported = n


def _h_jak_play(tr, m, keyword, fields, record):
    tr.play_returned = True
    tr._emit("The game's own (play) ran to the end and returned "
             "cleanly (%s)." % m.group(1))


def _h_jak_exit(tr, m, keyword, fields, record):
    tr.ended = True
    tr._emit("Shut down cleanly.")


# ------------------------------------------------------------------
# The rule table. Order matters: the first matching rule wins, so
# specific families sit above the generic ones they resemble.
# A rule's game set of None means "any game"; once the stream has
# identified itself, rules for other games are skipped.
# ------------------------------------------------------------------

_RULES = [
    # common witness family
    (None, re.compile(r"\bW31HEAD\b(?:.*build=(.+))?$"), _h_head),
    (None, re.compile(r"\bW31END\b"), _h_end),
    # Serious Sam
    ({"SAM"}, re.compile(r"^Serious Sam 3DS Build \d+"),
     _h_sam_banner),
    ({"SAM"}, re.compile(r"\bW31LOAD newgame\b"), _h_load_newgame),
    ({"SAM"}, re.compile(r"\bW31LOAD stage=([\w-]+)"), _h_load_stage),
    ({"SAM"}, re.compile(r"\b(BADPOS|BADIDX|HEAVY) #(\d+)"),
     _h_bad_draw),
    ({"SAM"}, re.compile(r"\bW44CENSUS\b"), _h_census),
    ({"SAM"}, re.compile(r"\bHEAL attempt=(\d+)"), _h_heal_attempt),
    ({"SAM"}, re.compile(r"\bHEAL result .*pend=(\d+)->(\d+)"),
     _h_heal_result),
    ({"SAM"}, re.compile(r"\bFIRSTBEGIN\b"), _h_firstbegin),
    ({"SAM"}, re.compile(r"\bMEMFAIL\b"), _h_memfail),
    ({"SAM"}, re.compile(r"\bMEM heap=\d+KB linear=\d+KB "
                         r"linfree=(\d+)KB"), _h_mem),
    ({"SAM"}, re.compile(r"\bWDSTALL\b.*\bstall=(\d+)"), _h_wdstall),
    ({"SAM"}, re.compile(r"\bPHASE\b.*\bwineng=(\d+) winms=(\d+)"),
     _h_phase),
    # Jedi Knight
    ({"JK"}, re.compile(r"\bMODELDUMP\b"), _h_modeldump),
    ({"JK"}, re.compile(r"\bBSPSLOT\b"), _h_bspslot),
    ({"JK"}, re.compile(r"\bPACK16 rgb565=(\d+) rgba4=(\d+) "
                        r"saved=(\d+)"), _h_pack16),
    ({"JK"}, re.compile(r"\bJKBTM state=(\w+)"), _h_jkbtm),
    ({"JK"}, re.compile(r"C3D_TexInit.*failed"), _h_texinit),
    ({"JK"}, re.compile(r"Sys_Error[:\s]*(.*)$"), _h_syserror),
    # Jak and Daxter
    ({"JAK"}, re.compile(r"^BOOT begin\b"), _h_jak_boot),
    ({"JAK"}, re.compile(r"\bGK init\b.*syms=(\d+) funcs=(\d+) "
                         r"types=(\d+)"), _h_jak_gk),
    ({"JAK"}, re.compile(r"\bDGO verdict (\w+)\.DGO objs=(\d+) "
                         r"linked=(\d+).*?fixups=(\d+).*?"
                         r"miss=(\d+)"), _h_jak_dgo),
    ({"JAK"}, re.compile(r"\[STATE ERROR\]"), _h_jak_state_error),
    ({"JAK"}, re.compile(r"\bPLAY returned (\S+)", re.IGNORECASE),
     _h_jak_play),
    ({"JAK"}, re.compile(r"^EXIT clean\b"), _h_jak_exit),
]
