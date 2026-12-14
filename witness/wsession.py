#!/usr/bin/env python3
"""wsession.py -- session layer over discovery.py for the 3DS Capture viewer.

Python 3, standard library ONLY. Front-end agnostic (no UI imports), like
discovery.py. This module does NOT modify discovery.py: it wraps its
primitives (state file load/save, constants, local_hosts) and adds the
three things lane C4 found missing (DISC-EDGE.md F1/F2/F4):

  1. A SESSION with automatic reconnect (PROTOCOL section 6.4.5):
     stream loss -> TRY_LAST_KNOWN once -> SWEEP -> reconnect, with
     bounded exponential backoff. After a bounded number of cycles the
     session stops in state EXHAUSTED (the MANUAL_NEEDED outcome) and
     waits for the user. There is no infinite reconnect loop in any path.

  2. IDENTITY GATING (coordinator's decision on C4 finding F2):
     A bare TCP connect proves NOTHING about identity. It is only a
     hint that a real handshake is worth attempting. An address may be
     persisted as last-known ONLY after one of:
       (a) a valid discovery reply -- exact 12-byte length, "WCFP!"
           magic, nonce echo byte-equal to the probe's nonce, advertised
           port != 0, protocol version == discovery.PROTOCOL_VERSION
           (the pin is read from discovery.py at call time, so the
           FIX-C2b strictness integration and any future pin change are
           inherited, never forked here); or
       (b) a CRC-valid WCF2 frame received on the stream connection
           (header passing PROTOCOL section 2.6 rules 1-6 and payload
           CRC-32 matching, section 2.7 zlib parameters).
     discovery.save_state() is called from exactly one place in this
     module (_persist_identified) and that function refuses to run
     without one of those two proofs.

  3. ENUMERATION: enumerate_consoles() returns EVERY console that
     answers a sweep, in deterministic order (numeric IP, then port) --
     no thread-completion race. connect() picks the first entry of that
     same deterministic order, so a cold start with two consoles is
     stable and a future picker can present the full list.

Connect stack (DESIGN section 4.2, PROTOCOL section 6.4):
  last-known (strict UDP probe only -- never a bare TCP check)
  -> UDP sweep (enumerated, deterministic)
  -> TCP-hint sweep: hosts that accept TCP are *candidates only*; each
     is connected and must produce a CRC-valid WCF2 frame within the
     frame timeout before it counts as a console at all
  -> manual entry (Session.manual_connect): the always-works floor.
     A typed address is returned as an unverified candidate even when
     nothing answers (discovery.manual_entry passthrough semantics),
     but it is NOT persisted until identity is proven per the rule
     above -- by a valid discovery reply, or later by
     Session.note_valid_frame() once the stream delivers one.

Stream monitoring: the session owns the stream socket. A monitor
thread peeks with MSG_PEEK (consuming nothing the viewer needs) to
notice EOF/errors, and also offers Session.check_stream() for viewers
that prefer to poll. On loss, the reconnect cycle runs on the monitor
thread and on_reconnect callbacks fire with the new socket.

WCF2 frames already consumed by the identity handshake are not lost:
they are returned to the caller (Session.pending_frame) and any extra
bytes read past the frame stay in Session.buffered.

MULTI-CONSOLE (lane s2-multiconsole, R6): a Session may be PINNED to a
chosen console via the `target` argument (Session(target=...) or
connect(target=...); a ConsoleInfo, an (ip, data_port) tuple, or a
bare ip string). When a target is set, EVERY step of the connect stack
is filtered to it: last-known is only accepted if it IS the target,
the sweep only adopts the target's enumeration entry, and the TCP-hint
pass only handshakes the target's address. reconnect() re-runs
connect(), so a pinned session recovers to the SAME console after a
drop -- it can exhaust to EXHAUSTED, but it can never silently adopt a
different console that happens to be answering. With no target, the
original deterministic behaviour is unchanged (lowest (IP, port)
enumeration entry wins). manual_connect() also pins the target: a
deliberate manual choice is a choice.
"""

import concurrent.futures
import ipaddress
import os
import socket
import struct
import threading
import time
import zlib

import wdiscovery as discovery  # noqa: E402  -- VENDORED for The
# Witness v4.2 from lanes/s2-fix-session/session.py (app-local name
# wsession.py): the only change from the lane file is this import --
# the lane wrapped lanes/discovery-viewer/discovery.py, the app wraps
# its vendored twin wdiscovery.py (same file, re-vendored v4.2).

__all__ = [
    "Session", "SessionConfig", "ConsoleInfo", "enumerate_consoles",
    "strict_udp_probe", "tcp_hint", "read_wcf2_frame", "validate_wcf2_frame",
    "PROOF_DISCOVERY", "PROOF_FRAME", "SessionError",
]

PROOF_DISCOVERY = "discovery-reply"
PROOF_FRAME = "wcf2-frame"

# Session states (PROTOCOL section 6.4 names, plus EXHAUSTED for the
# bounded-backoff stop that 6.4.5 describes as "falls through to
# MANUAL_ENTRY and auto-reconnect stops").
ST_IDLE = "IDLE"
ST_TRY_LAST = "TRY_LAST_KNOWN"
ST_SWEEP = "SWEEP"
ST_CONNECTING = "CONNECTING"
ST_STREAMING = "STREAMING"
ST_MANUAL = "MANUAL_NEEDED"
ST_EXHAUSTED = "EXHAUSTED"
ST_CLOSED = "CLOSED"

# Layout per PROTOCOL 2.3: magic, version, header_len, screen_id, flags,
# frame_counter u32, slice_index, slice_count, quality, colour_format,
# width u16, height u16, payload_len u32, capture_tick_ms u32, crc u32.
_WCF2_HEADER = struct.Struct("<4sBBBBIBBBBHHIII")
assert _WCF2_HEADER.size == 32, _WCF2_HEADER.size
_FLAG_STREAM_END = 0x04
_MAX_PAYLOAD = 163840
_SCREEN_DIMS = {0: (400, 240), 1: (320, 240)}
# Half-res amendment SS4, same rule as wcapture.parse_header.
_HALF_DIMS = {0: (200, 120), 1: (160, 120)}
_FLAG_RES_HALF = 0x08


class SessionError(Exception):
    """Raised for unrecoverable session misuse (not for 'no console')."""


def _normalize_target(target):
    """Normalize a chosen-console target to (ip_str, data_port) or
    None. Accepts a ConsoleInfo, an (ip, port) tuple/list, a dict with
    ip/data_port keys (e.g. a discovery state dict), or a bare ip
    string (port defaults to discovery.DATA_PORT)."""
    if target is None:
        return None
    if isinstance(target, ConsoleInfo):
        return (target.ip, target.data_port)
    if isinstance(target, dict):
        return (str(target["ip"]),
                int(target.get("data_port", discovery.DATA_PORT)))
    if isinstance(target, (tuple, list)):
        return (str(target[0]), int(target[1]))
    return (str(target), discovery.DATA_PORT)


class ConsoleInfo:
    """One identified (or candidate) console.

    verified=True means identity is proven (proof is PROOF_DISCOVERY or
    PROOF_FRAME) and the entry may be persisted. verified=False entries
    are candidates only (manual passthrough, or a TCP hint not yet
    frame-validated) and must never reach the state file.
    """

    __slots__ = ("ip", "data_port", "protocol_version", "how_found",
                 "verified", "proof")

    def __init__(self, ip, data_port, protocol_version=None,
                 how_found=None, verified=False, proof=None):
        self.ip = str(ip)
        self.data_port = int(data_port)
        self.protocol_version = protocol_version
        self.how_found = how_found
        self.verified = bool(verified)
        self.proof = proof

    def sort_key(self):
        return (int(ipaddress.ip_address(self.ip)), self.data_port)

    def as_tuple(self):
        return (self.ip, self.data_port, self.how_found)

    def __eq__(self, other):
        if isinstance(other, ConsoleInfo):
            return self.as_tuple() == other.as_tuple()
        if isinstance(other, tuple):
            return self.as_tuple() == other
        return NotImplemented

    def __hash__(self):
        return hash(self.as_tuple())

    def __repr__(self):
        return (f"ConsoleInfo({self.ip}:{self.data_port} "
                f"how={self.how_found} verified={self.verified} "
                f"proof={self.proof} version={self.protocol_version})")


class SessionConfig:
    """Tunables. Defaults mirror discovery.py / PROTOCOL section 6.6
    scale; tests shrink them. Backoff is bounded by construction:
    at most max_reconnect_cycles discovery cycles, delays doubling
    from backoff_base_s and capped at backoff_cap_s."""

    def __init__(self, udp_timeout=discovery.UDP_TIMEOUT,
                 tcp_timeout=discovery.TCP_TIMEOUT,
                 frame_timeout=2.0,
                 sweep_deadline=discovery.UDP_SWEEP_DEADLINE,
                 max_reconnect_cycles=5,
                 backoff_base_s=0.5, backoff_cap_s=8.0,
                 monitor_poll_s=0.1):
        self.udp_timeout = udp_timeout
        self.tcp_timeout = tcp_timeout
        self.frame_timeout = frame_timeout
        self.sweep_deadline = sweep_deadline
        self.max_reconnect_cycles = max_reconnect_cycles
        self.backoff_base_s = backoff_base_s
        self.backoff_cap_s = backoff_cap_s
        self.monitor_poll_s = monitor_poll_s

    def backoff_delay(self, cycle):
        """Delay before reconnect cycle `cycle` (0-based). Bounded."""
        return min(self.backoff_base_s * (2 ** cycle), self.backoff_cap_s)


# ---------------------------------------------------------- identity core

def strict_udp_probe(ip, timeout=None, expected_version=None):
    """One unicast WCFP probe with FULL section 6.2 validation.

    Returns (data_port, version) only if the reply is exactly 12 bytes,
    magic "WCFP!", nonce echo byte-equal, advertised port != 0, and
    version == expected_version (default: discovery.PROTOCOL_VERSION,
    read at call time). Returns ("version-mismatch", seen_version) --
    a 2-tuple whose first element is that string -- when everything
    except the version is valid, so callers can surface the section 6.2
    diagnostic. Returns None for no/invalid reply. This is stricter
    than discovery._udp_probe_one as shipped (which accepts trailing
    garbage and any version); FIX-C2b's fixed copy closes the same
    gaps in discovery.py itself -- see FIX-SESSION.md.
    """
    if timeout is None:
        timeout = discovery.UDP_TIMEOUT
    if expected_version is None:
        expected_version = discovery.PROTOCOL_VERSION
    ip = str(ipaddress.ip_address(str(ip)))
    nonce = os.urandom(4)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout)
        # Connected UDP (same sandbox workaround as discovery.py).
        sock.connect((ip, discovery.DISCOVERY_PORT))
        sock.send(discovery.PROBE_MAGIC + nonce)
        data = sock.recv(64)
    except OSError:
        return None
    finally:
        sock.close()
    if len(data) != discovery.RESPONSE_LEN:      # exact length, no more
        return None
    if not data.startswith(discovery.RESPONSE_MAGIC):
        return None
    if data[5:9] != nonce:
        return None
    port, version = struct.unpack_from("<HB", data, 9)
    if port == 0:
        return None
    if version != expected_version:
        return ("version-mismatch", version)
    return (port, version)


def tcp_hint(ip, data_port=discovery.DATA_PORT, timeout=None):
    """True if a TCP connect succeeds. A HINT ONLY: per the identity
    rule this proves nothing, identifies nothing, persists nothing.
    Its sole legitimate use is deciding a real handshake (a WCF2 frame
    wait) is worth attempting at that address."""
    if timeout is None:
        timeout = discovery.TCP_TIMEOUT
    try:
        with socket.create_connection((str(ip), int(data_port)),
                                      timeout=timeout):
            return True
    except OSError:
        return False


def validate_wcf2_frame(header_bytes, payload):
    """True iff header passes PROTOCOL 2.6 rules 1-6 and the payload
    CRC-32 (2.7, zlib parameters) matches rule 7."""
    if len(header_bytes) != 32:
        return False
    (magic, version, header_len, screen_id, _flags, _counter,
     slice_index, slice_count, _quality, colour_format,
     width, height, payload_len, _tick, crc) = _WCF2_HEADER.unpack(
        header_bytes)
    if magic != b"WCF2" or version != 2 or header_len != 32:
        return False
    if screen_id not in _SCREEN_DIMS:
        return False
    half = (width, height) == _HALF_DIMS[screen_id]
    if not half and _SCREEN_DIMS[screen_id] != (width, height):
        return False
    if bool(_flags & _FLAG_RES_HALF) != half:
        return False
    if slice_count != (4 if half else 8):
        return False
    if slice_index != 0 or colour_format != 0:
        return False
    if payload_len > _MAX_PAYLOAD:
        return False
    if payload_len == 0 and not (_flags & _FLAG_STREAM_END):
        return False
    if len(payload) != payload_len:
        return False
    return (zlib.crc32(payload) & 0xFFFFFFFF) == crc


def _recv_exactly(sock, n, deadline):
    buf = bytearray()
    while len(buf) < n:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise socket.timeout("frame read deadline")
        sock.settimeout(remaining)
        chunk = sock.recv(n - len(buf))
        if chunk == b"":
            raise ConnectionError("stream closed during frame read")
        buf.extend(chunk)
    return bytes(buf)


def read_wcf2_frame(sock, timeout=2.0):
    """Read one WCF2 frame from sock. Returns (header_bytes, payload)
    if it is CRC-valid per validate_wcf2_frame, else None (timeout,
    close, bad header, or CRC mismatch all yield None -- a single CRC
    failure does not prove a *different* device either, so callers treat
    None as 'no identity proof from this connection')."""
    deadline = time.monotonic() + timeout
    try:
        header = _recv_exactly(sock, 32, deadline)
        (_m, _v, _h, _s, _f, _c, _si, _sc, _q, _cf, _w, _hh,
         payload_len, _t, _crc) = _WCF2_HEADER.unpack(header)
        if payload_len > _MAX_PAYLOAD:
            return None
        payload = _recv_exactly(sock, payload_len, deadline) \
            if payload_len else b""
    except (OSError, ConnectionError, struct.error):
        return None
    if not validate_wcf2_frame(header, payload):
        return None
    return (header, payload)


# ------------------------------------------------------------ enumeration

def enumerate_consoles(hosts=None, config=None, state_path=None):
    """Sweep `hosts` (default discovery.local_hosts()) with strict UDP
    probes and return EVERY answering console as a verified
    ConsoleInfo, sorted deterministically by (numeric IP, port).

    All probes run concurrently but results are collected for the whole
    pass (bounded by config.sweep_deadline) and sorted -- the result
    never depends on thread completion order (fixes C4 F4's race).
    Version-mismatched responders are not consoles for this viewer:
    they are excluded here and reported via Session.last_diagnostics
    when enumeration runs inside a Session; this function's contract
    is 'consoles the viewer may connect to'. Nothing is persisted.
    """
    cfg = config or SessionConfig()
    if hosts is None:
        hosts = discovery.local_hosts()
    hosts = [str(h) for h in hosts]
    found = {}
    diagnostics = []
    if hosts:
        executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=min(64, len(hosts)))
        try:
            futures = {executor.submit(strict_udp_probe, ip,
                                       cfg.udp_timeout): ip
                       for ip in hosts}
            try:
                for fut in concurrent.futures.as_completed(
                        futures, timeout=cfg.sweep_deadline):
                    ip = futures[fut]
                    try:
                        hit = fut.result()
                    except Exception:  # noqa: BLE001 -- a bad probe is a miss
                        hit = None
                    if hit is None:
                        continue
                    if hit[0] == "version-mismatch":
                        diagnostics.append(
                            f"{ip}: capture console answered but speaks "
                            f"protocol version {hit[1]} "
                            f"(viewer expects {discovery.PROTOCOL_VERSION})")
                        continue
                    port, version = hit
                    found[ip] = ConsoleInfo(ip, port, version,
                                            discovery.HOW_UDP,
                                            verified=True,
                                            proof=PROOF_DISCOVERY)
            except concurrent.futures.TimeoutError:
                pass
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
    result = sorted(found.values(), key=lambda c: c.sort_key())
    enumerate_consoles.last_diagnostics = diagnostics
    return result


enumerate_consoles.last_diagnostics = []


# ---------------------------------------------------------------- session

class Session:
    """A streaming session to one console, with bounded auto-reconnect.

    Usage:
        s = Session(state_path=..., hosts=[...])
        info = s.connect()          # ConsoleInfo or None (-> MANUAL)
        sock = s.sock               # owned by the session
        ... viewer reads frames from sock ...
        s.start_monitor()           # auto-reconnect on stream loss
        s.close()

    Callbacks (all optional, called on the monitor thread for
    reconnect events): on_state(state), on_reconnect(info, sock),
    on_exhausted(last_error).
    """

    def __init__(self, state_path=None, hosts=None, config=None,
                 on_state=None, on_reconnect=None, on_exhausted=None,
                 target=None):
        self.state_path = state_path
        self.hosts = hosts
        self.target = _normalize_target(target)  # (ip, port) or None
        self.config = config or SessionConfig()
        self.on_state = on_state
        self.on_reconnect = on_reconnect
        self.on_exhausted = on_exhausted
        self.state = ST_IDLE
        self.info = None            # current ConsoleInfo (verified)
        self.sock = None            # current stream socket (owned)
        self.pending_frame = None   # (header, payload) consumed by a
                                    # frame-proof handshake, if any
        self.last_diagnostics = []  # e.g. version-mismatch messages
        self.reconnect_count = 0
        self._stop = threading.Event()
        self._monitor = None
        self._lock = threading.Lock()

    # -- state / persistence -------------------------------------------
    def _set_state(self, state):
        self.state = state
        if self.on_state is not None:
            self.on_state(state)

    def _persist_identified(self, info):
        """THE ONLY save_state call site in this module. Refuses any
        info that is not identity-proven (coordinator's F2 decision)."""
        if not info.verified or info.proof not in (PROOF_DISCOVERY,
                                                   PROOF_FRAME):
            raise SessionError(
                f"refusing to persist unproven identity: {info!r}")
        try:
            discovery.save_state(info.ip, info.data_port, info.how_found,
                                 info.protocol_version, self.state_path)
        except OSError:
            # Persisting last-known is a convenience; a read-only or
            # full state folder must not abort an established session.
            pass

    def note_valid_frame(self, info=None):
        """Viewer hook: the stream delivered a CRC-valid WCF2 frame
        for a connection whose identity was not yet proven (the manual
        passthrough path). Promotes + persists it per section 6.4.4."""
        info = info or self.info
        if info is None:
            raise SessionError("note_valid_frame with no console info")
        info.verified = True
        info.proof = PROOF_FRAME
        self._persist_identified(info)
        return info

    # -- connect stack ---------------------------------------------------
    def _try_last_known(self):
        """Strict-UDP verification of the persisted address. A bare TCP
        answer is NOT consulted: it cannot prove identity (F2)."""
        state = discovery.load_state(self.state_path)
        if state is None:
            return None
        ip = str(state["ip"])
        hit = strict_udp_probe(ip, timeout=min(
            self.config.udp_timeout, discovery.LAST_KNOWN_TIMEOUT))
        if hit is None:
            return None
        if hit[0] == "version-mismatch":
            self.last_diagnostics.append(
                f"{ip}: capture console answered but speaks protocol "
                f"version {hit[1]} (viewer expects "
                f"{discovery.PROTOCOL_VERSION})")
            return None
        port, version = hit
        if self.target is not None and (ip, port) != self.target:
            return None   # pinned session: last-known is another
                          # console -- not ours, do not adopt it
        return ConsoleInfo(ip, port, version, discovery.HOW_LAST_KNOWN,
                           verified=True, proof=PROOF_DISCOVERY)

    def _tcp_hint_candidates(self, hosts):
        """Hosts that accept TCP, in deterministic order. Candidates
        only -- each still owes a CRC-valid frame before it is a
        console. Used after the UDP sweep finds nothing."""
        hits = []
        if not hosts:
            return hits
        executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=min(64, len(hosts)))
        try:
            futures = {executor.submit(tcp_hint, ip,
                                       discovery.DATA_PORT,
                                       self.config.tcp_timeout): ip
                       for ip in hosts}
            try:
                for fut in concurrent.futures.as_completed(
                        futures, timeout=self.config.sweep_deadline):
                    try:
                        if fut.result():
                            hits.append(futures[fut])
                    except Exception:  # noqa: BLE001
                        pass
            except concurrent.futures.TimeoutError:
                pass
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
        return sorted(hits, key=lambda h: int(ipaddress.ip_address(h)))

    def _open_stream(self, info, require_frame=False):
        """TCP-connect to info; optionally require a CRC-valid frame
        before accepting (the TCP-hint path). Returns the socket or
        None. On frame proof, info is promoted and the frame is kept
        in self.pending_frame so no stream data is lost."""
        try:
            sock = socket.create_connection(
                (info.ip, info.data_port), timeout=self.config.tcp_timeout
                if not require_frame else max(self.config.tcp_timeout,
                                              self.config.frame_timeout))
        except OSError:
            return None
        if require_frame:
            frame = read_wcf2_frame(sock, timeout=self.config.frame_timeout)
            if frame is None:
                sock.close()
                return None
            info.verified = True
            info.proof = PROOF_FRAME
            info.how_found = discovery.HOW_TCP
            self.pending_frame = frame
        return sock

    def _adopt(self, info, sock):
        sock.settimeout(None)   # streaming sockets block; the monitor
                                # manages its own non-blocking peeks
        self.info = info
        self.sock = sock
        self._persist_identified(info)   # info is verified by contract
        self._set_state(ST_STREAMING)
        return info

    def connect(self, target=None):
        """Run the DESIGN 4.2 stack once. Returns a verified
        ConsoleInfo with self.sock open, or None (state MANUAL_NEEDED;
        the caller offers manual entry -- the floor is never removed).

        `target` (ConsoleInfo / (ip, port) / ip string) pins this
        session to a chosen console for this and every later
        reconnect(); see the module docstring's MULTI-CONSOLE note.
        Passing target=None leaves any existing pin in place; clear it
        explicitly with `session.target = None` if ever needed.
        """
        if target is not None:
            self.target = _normalize_target(target)
        self.pending_frame = None
        self.last_diagnostics = []
        # 1. Last-known, strictly verified.
        self._set_state(ST_TRY_LAST)
        info = self._try_last_known()
        if info is not None:
            self._set_state(ST_CONNECTING)
            sock = self._open_stream(info)
            if sock is not None:
                return self._adopt(info, sock)
            # Verified console that will not stream right now: fall
            # through to the sweep per 6.4.4 origin=LAST_KNOWN.
        # 2. UDP sweep, enumerated + deterministic.
        self._set_state(ST_SWEEP)
        hosts = self.hosts if self.hosts is not None \
            else discovery.local_hosts()
        consoles = enumerate_consoles(hosts, self.config,
                                      self.state_path)
        self.last_diagnostics.extend(enumerate_consoles.last_diagnostics)
        if self.target is not None:
            consoles = [c for c in consoles
                        if (c.ip, c.data_port) == self.target]
        if consoles:
            info = consoles[0]     # deterministic: lowest (IP, port);
                                   # with a pin, the target's own entry
            self._set_state(ST_CONNECTING)
            sock = self._open_stream(info)
            if sock is not None:
                return self._adopt(info, sock)
        # 3. TCP hints only: a connect earns a handshake attempt, and
        #    only a CRC-valid frame earns identity + persistence.
        #    A pinned session does not even KNOCK on other consoles'
        #    stream ports: a bare hint connect would seize a real
        #    console's single viewer slot (PROTOCOL 1.2) -- found by
        #    lane s2-multiconsole's test (d), where the unpinned hint
        #    pass briefly became the other console's "viewer".
        hint_hosts = hosts if self.target is None else \
            [h for h in hosts if h == self.target[0]]
        for ip in self._tcp_hint_candidates(hint_hosts):
            cand = ConsoleInfo(ip, self.target[1] if self.target
                               else discovery.DATA_PORT, None,
                               discovery.HOW_TCP, verified=False)
            self._set_state(ST_CONNECTING)
            sock = self._open_stream(cand, require_frame=True)
            if sock is not None:
                return self._adopt(cand, sock)
        self._set_state(ST_MANUAL)
        return None

    def manual_connect(self, ip, data_port=discovery.DATA_PORT):
        """Manual entry -- the always-works floor (DESIGN 4.2.3).

        Validates via discovery.manual_entry passthrough (raises
        ValueError on a malformed address). A strict discovery reply
        proves identity immediately (persisted). Otherwise, per
        PROTOCOL 6.4.6, manual entry goes straight to CONNECTING with
        no probe/frame pre-read: the candidate is returned UNVERIFIED
        with a live socket if TCP connected (the floor: the user typed
        it, the viewer may try to stream), and the state file is left
        untouched until the viewer reports a CRC-valid frame via
        note_valid_frame(). Returns (ConsoleInfo, sock|None).
        """
        found_ip, found_port, _how = discovery.manual_entry(
            ip, data_port, verify=False)
        info = ConsoleInfo(found_ip, found_port, None,
                           discovery.HOW_MANUAL, verified=False)
        self.target = (info.ip, info.data_port)  # a manual choice
                                                  # pins the session
        hit = strict_udp_probe(found_ip, timeout=self.config.udp_timeout)
        if hit is not None and hit[0] != "version-mismatch":
            port, version = hit
            info.data_port = port
            info.protocol_version = version
            info.verified = True
            info.proof = PROOF_DISCOVERY
        sock = self._open_stream(info)  # 6.4.6: straight to CONNECTING
        if sock is not None and info.verified:
            self._adopt(info, sock)
        elif sock is not None:
            # Unverified manual floor: stream attempt allowed, state
            # file NOT touched (persistence awaits a valid frame).
            self.info = info
            self.sock = sock
            self._set_state(ST_STREAMING)
        return info, sock

    # -- stream loss + bounded reconnect (6.4.5) -------------------------
    def check_stream(self):
        """Poll-style loss detection for viewers that do not use the
        monitor thread. True = stream alive (or no stream). Uses
        MSG_PEEK: consumes nothing."""
        sock = self.sock
        if sock is None:
            return False
        try:
            sock.setblocking(False)
            try:
                data = sock.recv(1, socket.MSG_PEEK)
            finally:
                sock.setblocking(True)
            return data != b""
        except BlockingIOError:
            return True
        except OSError:
            return False

    def _close_sock(self):
        with self._lock:
            sock, self.sock = self.sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def reconnect(self):
        """One bounded 6.4.5 chain: TRY_LAST_KNOWN once, then SWEEP
        cycles with exponential backoff, at most
        config.max_reconnect_cycles cycles total. Returns the new
        ConsoleInfo, or None with state EXHAUSTED (auto-reconnect
        stops; the user/manual floor remains). Never loops forever."""
        self._close_sock()
        for cycle in range(self.config.max_reconnect_cycles):
            if self._stop.is_set():
                return None
            if cycle > 0:
                delay = self.config.backoff_delay(cycle - 1)
                if self._stop.wait(delay):
                    return None
            info = self.connect()
            if info is not None:
                self.reconnect_count += 1
                return info
        self._set_state(ST_EXHAUSTED)
        if self.on_exhausted is not None:
            self.on_exhausted(self.last_diagnostics)
        return None

    def start_monitor(self):
        """Background thread: notice stream loss (MSG_PEEK poll) and
        run reconnect() automatically. Fires on_reconnect(info, sock)
        after a successful recovery, on_exhausted when bounded
        retries run out."""
        if self._monitor is not None and self._monitor.is_alive():
            return self._monitor

        def loop():
            while not self._stop.is_set():
                if self.sock is not None and not self.check_stream():
                    info = self.reconnect()
                    if info is None:
                        return
                    if self.on_reconnect is not None:
                        self.on_reconnect(info, self.sock)
                self._stop.wait(self.config.monitor_poll_s)

        self._monitor = threading.Thread(target=loop, daemon=True,
                                         name="session-monitor")
        self._monitor.start()
        return self._monitor

    def close(self):
        self._stop.set()
        self._close_sock()
        if self._monitor is not None:
            self._monitor.join(timeout=2)
            self._monitor = None
        self._set_state(ST_CLOSED)
