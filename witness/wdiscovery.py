#!/usr/bin/env python3
"""wdiscovery.py -- viewer-side console discovery for the 3DS Capture viewer.

(Review pass 2026-12-13: load_state validates the saved port, a failed
state-file write no longer aborts a successful discovery, and
local_hosts() sweeps the egress interface's /24 first and skips
loopback/link-local -- so the SHA-256 below describes the original
vendored file, not this one.)

VENDORED into The Witness v4.2 from the discovery-viewer lane
(~/workspace/3ds-capture/lanes/discovery-viewer/discovery.py,
SHA-256 d729c2b3c619bd1d4f267358a117850bdab962e187528db8779
aa2af79e33b25 -- the post-FIX-DISC-PERSIST aligned file:
protocol v2, strict probe validation, and the identity rule --
a bare TCP connect is a hint only; an address is persisted only
after a valid discovery reply or a CRC-valid WCF2 frame),
unchanged except for this note and the module name above:
wcapture.py drives it for the CAPTURE tab's discovery stack.

Python 3, standard library ONLY. No UI imports (no tkinter): this module is
meant to be imported by both the standalone viewer and the future Witness
Capture tab (DESIGN.md section 3.3 / Phase 3), so it must stay front-end
agnostic.

Implements the DESIGN.md section 4.2 discovery fallback stack, in order:

  1. Last-known IP first -- persisted in a JSON state file across runs and
     tried first on its remembered data port.
  2. Unicast probe sweep of the local /24 -- NEVER broadcast-dependent (the
     Witness's UDP broadcast discovery never once fired on Nate's network;
     see DESIGN.md section 4.2). Two unicast passes:
       a. UDP probe sweep (coordinator pin, below), threaded, short timeouts.
       b. TCP-connect sweep fallback: a plain TCP connect to the data port
          (this is how Spike #1's viewer --probe works today). Per the
          identity rule below, a bare connect is a HINT ONLY: it earns the
          host a validation attempt (a fresh UDP probe, then a wait for a
          CRC-valid WCF2 frame on a new connection), never an identification
          or a persistence on its own.
  3. Manual IP entry -- the always-works floor, via manual_entry(). It is a
     passthrough: a syntactically valid typed address is returned even if no
     probe answers, because the floor must never be removed in favour of
     "smarter" discovery.

Identity rule (coordinator decision on DISC-EDGE finding F2; PROTOCOL
section 6.4.4; DECISIONS D19/D27): a bare TCP connect proves NOTHING.
An address may be persisted as last-known ONLY after (a) a valid
discovery reply (the strict UDP probe in _udp_probe_one), or (b) a
CRC-valid WCF2 frame received from that address (header passing
PROTOCOL section 2.6 rules 1-6, payload CRC-32 per section 2.7).
Every save_state() call site in this module sits behind one of those
two proofs; the TCP paths below never call it on a bare connect.

Coordinator pin -- the probe protocol:
  * Discovery port: UDP 39734.
  * Probe packet:   ASCII b"WCFP?" + 4-byte nonce.
  * Response:       ASCII b"WCFP!" + 4-byte nonce echo
                    + 2-byte little-endian TCP data port
                    + 1-byte protocol version.
  * Default TCP data port: 39733 (a console may also be found by a plain
    TCP connect to that port).

Public API
----------
find_console(state_path=None, hosts=None, ...) -> (ip, data_port, how_found) | None
    Walk the whole stack. how_found is one of "last-known", "udp-probe",
    "wcf2-frame". On any automated success the result is persisted to the
    state file, so the next run tries it as last-known first. Hosts that
    merely accept a TCP connection are NOT successes: they are recorded
    as hints in find_console.last_tcp_hints and the result is None
    unless a hint validates (valid discovery reply / CRC-valid frame).

probe(ip, data_port=39733, ...) -> (ip, data_port, how_found) | None
    Probe a single target: UDP probe first, then a TCP hint plus a
    validation attempt (fresh UDP probe, then a CRC-valid WCF2 frame
    wait). how_found is "udp-probe" or "wcf2-frame"; a bare TCP connect
    alone returns None. Does not touch the state file unless state_path
    is passed, and then only on a validated hit.

manual_entry(ip, data_port=39733, ...) -> (ip, data_port, "manual")
    Validate and pass through a user-typed address. Raises ValueError on a
    malformed address. Persists to the state file only when the address
    actually answers a probe (an unverified typed address must not poison
    last-known for the next run).

State file
----------
JSON, managed entirely by this module:
    {"ip": "192.168.1.42", "data_port": 39733,
     "protocol_version": 2, "how_found": "udp-probe",
     "updated_unix": 1765500000.0}
Default location: discovery-state.json next to this module. A missing or
corrupt state file is treated as "no last-known" and never raises.

Timing bounds
-------------
Every phase is deadline-bounded. With the defaults, a full find_console()
over one /24 with nothing listening finishes in well under
OVERALL_TIMEOUT_DEFAULT (15 s): each sweep pass runs on a thread pool and
is cut off at its per-pass deadline, and each single probe waits at most
its short timeout.
"""

import concurrent.futures
import ipaddress
import json
import os
import socket
import struct
import time
import zlib

__all__ = [
    "DATA_PORT", "DISCOVERY_PORT", "PROTOCOL_VERSION",
    "HOW_LAST_KNOWN", "HOW_UDP", "HOW_TCP", "HOW_MANUAL", "HOW_FRAME",
    "find_console", "probe", "manual_entry", "tcp_hint",
    "load_state", "save_state", "clear_state", "local_hosts",
]

# ------------------------------------------------------------------ pins

DATA_PORT = 39733            # TCP data (stream) port -- coordinator pin
DISCOVERY_PORT = 39734       # UDP discovery port -- coordinator pin
PROTOCOL_VERSION = 2         # version this viewer speaks/expects (WCF2, PROTOCOL.md S6)

PROBE_MAGIC = b"WCFP?"       # probe packet: magic + 4-byte nonce
RESPONSE_MAGIC = b"WCFP!"    # response: magic + nonce + port + version
_NONCE_LEN = 4
_RESPONSE = struct.Struct("<H B")  # after magic+nonce: u16 LE port, u8 version
RESPONSE_LEN = len(RESPONSE_MAGIC) + _NONCE_LEN + _RESPONSE.size  # 12

HOW_LAST_KNOWN = "last-known"
HOW_UDP = "udp-probe"
HOW_TCP = "tcp-connect"      # legacy label: a bare connect is now only a
                             # hint (see tcp_hint); it is never returned as
                             # a find/probe success and never persisted.
HOW_MANUAL = "manual"
HOW_FRAME = "wcf2-frame"     # identity proven by a CRC-valid WCF2 frame

DEFAULT_STATE_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "discovery-state.json")

UDP_TIMEOUT = 0.5            # s, per-host UDP probe wait
TCP_TIMEOUT = 0.35           # s, per-host TCP connect wait (matches spike viewer)
LAST_KNOWN_TIMEOUT = 1.0     # s, budget for verifying the last-known host
UDP_SWEEP_DEADLINE = 5.0     # s, hard cap for the whole UDP sweep pass
TCP_SWEEP_DEADLINE = 5.0     # s, hard cap for the whole TCP sweep pass
FRAME_VALIDATION_TIMEOUT = 2.0  # s, wait for a CRC-valid WCF2 frame when
                                # validating a TCP hint (PROTOCOL 6.4.4)
OVERALL_TIMEOUT_DEFAULT = 15.0  # s, documented bound for a default find_console()
_MAX_WORKERS = 64


# ------------------------------------------------------------- state file

def load_state(state_path=None):
    """Return the persisted state dict, or None if absent/corrupt."""
    path = state_path or DEFAULT_STATE_PATH
    try:
        with open(path, "r", encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict) or not state.get("ip"):
        return None
    try:
        ipaddress.ip_address(str(state["ip"]))
    except ValueError:
        return None
    # A hand-edited / damaged file must degrade to "no last-known",
    # never reach find_console() as a port that int() or connect()
    # rejects with a non-OSError (ValueError / OverflowError).
    raw_port = state.get("data_port", DATA_PORT)
    try:
        port = int(raw_port) if raw_port not in (None, "") else DATA_PORT
    except (TypeError, ValueError):
        return None
    if not 0 < port < 65536:
        return None
    state["data_port"] = port
    return state


def save_state(ip, data_port=DATA_PORT, how_found=None,
               protocol_version=None, state_path=None):
    """Persist (ip, data_port) as the last-known console. Returns the path."""
    path = state_path or DEFAULT_STATE_PATH
    state = {
        "ip": str(ip),
        "data_port": int(data_port),
        "protocol_version": protocol_version,
        "how_found": how_found,
        "updated_unix": time.time(),
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)  # atomic: a crash mid-write cannot corrupt state
    return path


def _persist(ip, data_port, how_found, protocol_version, state_path):
    """save_state() that can never break a successful discovery: the
    state file is a convenience, and its folder may be read-only
    (e.g. an install under Program Files). Returns True on success."""
    try:
        save_state(ip, data_port, how_found, protocol_version, state_path)
        return True
    except OSError:
        return False


def clear_state(state_path=None):
    """Forget the last-known console (no error if there is none)."""
    path = state_path or DEFAULT_STATE_PATH
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError:
        pass   # read-only / locked: forgetting is best-effort


# ------------------------------------------------------------ probe cores

def _new_nonce():
    return os.urandom(_NONCE_LEN)


def _udp_probe_one(ip, timeout=UDP_TIMEOUT):
    """Send one unicast WCFP probe; return (data_port, version) or None.

    A response counts only if the magic is WCFP! and the nonce echoes the
    one we sent -- a stray datagram from something else is not a console.
    The datagram must be exactly RESPONSE_LEN bytes (no trailing garbage)
    and its protocol version must equal this viewer's pinned
    PROTOCOL_VERSION -- anything else is not a console this viewer speaks
    to. (PROTOCOL.md section 6.2; strictness fix, lane s2-fix-discovery.)
    """
    nonce = _new_nonce()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout)
        # Connected UDP, not sendto(): the reply is then filtered to this
        # peer by the kernel, and connected sends are permitted in
        # sandboxes that refuse destination-addressed sendto() calls
        # (observed on the dev VM: sendto -> EPERM, connect+send fine).
        sock.connect((ip, DISCOVERY_PORT))
        sock.send(PROBE_MAGIC + nonce)
        data = sock.recv(64)
    except OSError:
        return None
    finally:
        sock.close()
    if len(data) != RESPONSE_LEN or not data.startswith(RESPONSE_MAGIC):
        return None
    if data[len(RESPONSE_MAGIC):len(RESPONSE_MAGIC) + _NONCE_LEN] != nonce:
        return None
    port, version = _RESPONSE.unpack_from(data, len(RESPONSE_MAGIC) + _NONCE_LEN)
    if port == 0:
        return None
    if version != PROTOCOL_VERSION:
        return None
    return port, version


def _tcp_probe_one(ip, data_port=DATA_PORT, timeout=TCP_TIMEOUT):
    """True if a plain TCP connect to (ip, data_port) succeeds."""
    try:
        with socket.create_connection((ip, data_port), timeout=timeout):
            return True
    except OSError:
        return False


def tcp_hint(ip, data_port=DATA_PORT, timeout=TCP_TIMEOUT):
    """True if a TCP connect succeeds. A HINT ONLY (identity rule): this
    proves nothing, identifies nothing, persists nothing. Its sole
    legitimate use is deciding a validation attempt (a discovery probe
    or a WCF2 frame wait) is worth making at that address."""
    return _tcp_probe_one(ip, data_port, timeout=timeout)


# ------------------------------------------- WCF2 frame identity proof
# Layout per PROTOCOL 2.3 (same shape the session layer validates):
# magic, version, header_len, screen_id, flags, frame_counter u32,
# slice_index, slice_count, quality, colour_format, width u16,
# height u16, payload_len u32, capture_tick_ms u32, crc u32.
_WCF2_HEADER = struct.Struct("<4sBBBBIBBBBHHIII")
assert _WCF2_HEADER.size == 32, _WCF2_HEADER.size
_FLAG_STREAM_END = 0x04
_MAX_PAYLOAD = 163840
_SCREEN_DIMS = {0: (400, 240), 1: (320, 240)}
# Half-res amendment SS4 (the rule wcapture.parse_header applies):
# 200x120 / 160x120 are legal too, with RES_HALF (bit 3) set iff the
# frame is half-res. Without this a half-res-only stream never proved
# identity through the TCP-hint path.
_HALF_DIMS = {0: (200, 120), 1: (160, 120)}
_FLAG_RES_HALF = 0x08


def _validate_wcf2_frame(header_bytes, payload):
    """True iff the header passes PROTOCOL 2.6 rules 1-6 and the payload
    CRC-32 (2.7, zlib parameters) matches."""
    if len(header_bytes) != _WCF2_HEADER.size:
        return False
    (magic, version, header_len, screen_id, flags, _counter,
     slice_index, slice_count, _quality, colour_format,
     width, height, payload_len, _tick, crc) = _WCF2_HEADER.unpack(
        header_bytes)
    if magic != b"WCF2" or version != PROTOCOL_VERSION \
            or header_len != _WCF2_HEADER.size:
        return False
    if screen_id not in _SCREEN_DIMS:
        return False
    half = (width, height) == _HALF_DIMS[screen_id]
    if not half and _SCREEN_DIMS[screen_id] != (width, height):
        return False
    if bool(flags & _FLAG_RES_HALF) != half:
        return False
    if slice_count != (4 if half else 8):
        return False
    if slice_index != 0 or colour_format != 0:
        return False
    if payload_len > _MAX_PAYLOAD:
        return False
    if payload_len == 0 and not (flags & _FLAG_STREAM_END):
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


def _read_wcf2_frame(sock, timeout=FRAME_VALIDATION_TIMEOUT):
    """Read one WCF2 frame from sock; True iff it is CRC-valid.

    Any failure (timeout, close, bad header fields, CRC mismatch) is
    False -- 'no identity proof from this connection'. Header fields
    are checked before the payload is read, so a non-WCF2 stream
    (e.g. a WCF1 simulator or a dumb listener that sends garbage)
    fails fast instead of waiting out the timeout.
    """
    deadline = time.monotonic() + timeout
    try:
        header = _recv_exactly(sock, _WCF2_HEADER.size, deadline)
        (_m, _v, _h, _s, _f, _c, _si, _sc, _q, _cf, _w, _hh,
         payload_len, _t, _crc) = _WCF2_HEADER.unpack(header)
        if payload_len > _MAX_PAYLOAD:
            return False
        # Cheap header sanity before spending time on the payload; the
        # full check (incl. CRC) runs in _validate_wcf2_frame below.
        if _m != b"WCF2" or _v != PROTOCOL_VERSION \
                or _h != _WCF2_HEADER.size:
            return False
        payload = _recv_exactly(sock, payload_len, deadline) \
            if payload_len else b""
    except (OSError, ConnectionError, struct.error):
        return False
    return _validate_wcf2_frame(header, payload)


def _validate_tcp_candidate(ip, data_port, udp_timeout=UDP_TIMEOUT,
                            tcp_timeout=TCP_TIMEOUT,
                            frame_timeout=FRAME_VALIDATION_TIMEOUT):
    """Validation attempt for a host known only as a TCP hint.

    Returns (data_port, version, how) with how == HOW_UDP if a fresh
    strict UDP probe answers, or how == HOW_FRAME if a new TCP
    connection delivers a CRC-valid WCF2 frame within frame_timeout.
    Returns None when neither proof arrives -- the hint stays a hint.
    This is the ONLY route by which a TCP-first host can be identified
    (and therefore persisted) in this module.
    """
    hit = _udp_probe_one(ip, timeout=udp_timeout)
    if hit is not None:
        port, version = hit
        return (port, version, HOW_UDP)
    try:
        sock = socket.create_connection(
            (ip, data_port),
            timeout=max(tcp_timeout, frame_timeout))
    except OSError:
        return None
    try:
        if _read_wcf2_frame(sock, timeout=frame_timeout):
            return (data_port, PROTOCOL_VERSION, HOW_FRAME)
    finally:
        sock.close()
    return None


def probe(ip, data_port=DATA_PORT, udp_timeout=UDP_TIMEOUT,
          tcp_timeout=TCP_TIMEOUT, state_path=None,
          frame_timeout=FRAME_VALIDATION_TIMEOUT):
    """Probe a single target. Returns (ip, data_port, how_found) or None.

    UDP probe first (its response can name a non-default data port).
    A bare TCP connect is only a hint: it triggers a validation attempt
    (fresh UDP probe, then a CRC-valid WCF2 frame wait) and counts as a
    hit only if that validation proves identity. Pass state_path to
    also persist a validated hit as last-known; by default the state
    file is left alone, and an unvalidated hint never touches it.
    """
    ip = str(ipaddress.ip_address(str(ip)))  # validates; raises ValueError
    hit = _udp_probe_one(ip, timeout=udp_timeout)
    if hit is not None:
        port, version = hit
        if state_path is not None:
            _persist(ip, port, HOW_UDP, version, state_path)
        return (ip, port, HOW_UDP)
    if _tcp_probe_one(ip, data_port, timeout=tcp_timeout):
        validated = _validate_tcp_candidate(
            ip, data_port, udp_timeout, tcp_timeout, frame_timeout)
        if validated is not None:
            port, version, how = validated
            if state_path is not None:
                _persist(ip, port, how, version, state_path)
            return (ip, port, how)
    return None


def manual_entry(ip, data_port=DATA_PORT, state_path=None, verify=True,
                 udp_timeout=UDP_TIMEOUT, tcp_timeout=TCP_TIMEOUT):
    """Manual IP entry -- the always-works floor (DESIGN.md section 4.2.3).

    Passthrough: validates the typed address and returns
    (ip, data_port, "manual") even when nothing answers a probe right now
    (the console may simply be off; the viewer will connect when it is on).
    Raises ValueError for a malformed address or port. If the address
    answers with a validated identity (probe() semantics: a valid
    discovery reply or a CRC-valid WCF2 frame -- never a bare TCP
    connect), the answering data port wins and the hit is persisted
    (when state_path is given) so the next run finds it via last-known.
    An unverified typed address is returned but NOT persisted.
    """
    ip = str(ipaddress.ip_address(str(ip).strip()))  # raises ValueError
    if not (0 < int(data_port) < 65536):
        raise ValueError(f"bad data port {data_port!r}")
    if verify:
        hit = probe(ip, data_port, udp_timeout, tcp_timeout)
        if hit is not None:
            found_ip, found_port, _how = hit
            if state_path is not None:
                _persist(found_ip, found_port, HOW_MANUAL, None, state_path)
            return (found_ip, found_port, HOW_MANUAL)
    return (ip, int(data_port), HOW_MANUAL)


# ---------------------------------------------------------------- sweeps

def local_hosts():
    """Host addresses of this machine's local /24, .1 through .254.

    Derived from the machine's own IPv4 address(es). Falls back to the
    loopback /24 (127.0.0.0/24) when no LAN address can be determined.
    """
    bases = []          # ordered: the egress interface FIRST
    try:
        # Egress-interface trick: a UDP "connect" sends nothing, but the
        # kernel picks the source address it would use for LAN traffic.
        # This is the network the console is almost certainly on, so it
        # is swept first (the sweep passes are deadline-bounded, and a
        # PC with WSL / Hyper-V / VPN adapters has several /24s).
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("192.168.0.1", 9))
            bases.append(sock.getsockname()[0])
        finally:
            sock.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None,
                                       socket.AF_INET):
            if info[4][0] not in bases:
                bases.append(info[4][0])
    except OSError:
        pass
    nets = []
    for base in bases:
        try:
            addr = ipaddress.ip_address(base)
        except ValueError:
            continue
        # Loopback (Debian-style 127.0.1.1 hostname entries) and
        # link-local 169.254/16 can never hold the console.
        if addr.is_unspecified or addr.is_loopback or addr.is_link_local:
            continue
        net = ipaddress.ip_network(f"{addr}/24", strict=False)
        if net not in nets:
            nets.append(net)
    if not nets:
        nets.append(ipaddress.ip_network("127.0.0.0/24"))
    hosts = []
    for net in nets:
        hosts.extend(str(host) for host in net.hosts())
    return hosts


def _sweep(hosts, probe_fn, deadline):
    """Run probe_fn(ip) over hosts on a thread pool; first hit wins.

    probe_fn returns a non-None result for a hit. The pass is cut off at
    `deadline` seconds no matter what; unfinished probes are abandoned
    (their own short timeouts end them immediately after).
    """
    hosts = list(hosts)
    if not hosts:
        return None
    executor = concurrent.futures.ThreadPoolExecutor(
        max_workers=min(_MAX_WORKERS, len(hosts)))
    try:
        futures = {executor.submit(probe_fn, ip): ip for ip in hosts}
        try:
            for future in concurrent.futures.as_completed(
                    futures, timeout=deadline):
                result = future.result()
                if result is not None:
                    return result
        except concurrent.futures.TimeoutError:
            return None
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
    return None


def _udp_sweep(hosts, timeout, deadline):
    def check(ip):
        hit = _udp_probe_one(ip, timeout=timeout)
        if hit is None:
            return None
        port, version = hit
        return (ip, port, HOW_UDP, version)
    return _sweep(hosts, check, deadline)


def _tcp_sweep(hosts, data_port, timeout, deadline):
    """First host that accepts a TCP connection, as a HINT candidate.

    Returns (ip, data_port, HOW_TCP, None) for the hinted host or None.
    A hint is not an identification: callers must run it through
    _validate_tcp_candidate before treating it as a console, and must
    never persist it on the strength of the connect alone.
    """
    def check(ip):
        if _tcp_probe_one(ip, data_port, timeout=timeout):
            return (ip, data_port, HOW_TCP, None)
        return None
    return _sweep(hosts, check, deadline)


# ------------------------------------------------------------ the stack

def find_console(state_path=None, hosts=None, data_port=DATA_PORT,
                 udp_timeout=UDP_TIMEOUT, tcp_timeout=TCP_TIMEOUT,
                 udp_deadline=UDP_SWEEP_DEADLINE,
                 tcp_deadline=TCP_SWEEP_DEADLINE,
                 persist=True, frame_timeout=FRAME_VALIDATION_TIMEOUT):
    """Walk the DESIGN.md 4.2 fallback stack; return a console or None.

    Returns (ip, data_port, how_found) with how_found in
    {"last-known", "udp-probe", "wcf2-frame"}, or None if no console
    proves its identity anywhere in the stack. Manual entry is not part
    of the walk -- it needs a human; call manual_entry() with what they
    typed.

    hosts: explicit iterable of addresses to sweep (tests, odd subnets).
    Default: local_hosts(), this machine's /24, .1-.254.
    persist: on an automated, identity-proven hit, save it as the
    last-known console. Bare-TCP hosts are never persisted; they are
    collected in find_console.last_tcp_hints (a list of (ip, data_port)
    from the most recent call) for diagnostics / a future picker.
    """
    find_console.last_tcp_hints = []
    # 1. Last-known first. Verified before it is trusted: a strict UDP
    #    probe, or -- if the address merely accepts TCP -- a validation
    #    attempt (fresh UDP probe, then a CRC-valid WCF2 frame wait).
    #    A bare TCP connect alone no longer counts: it cannot prove the
    #    remembered address still belongs to the console (F2).
    state = load_state(state_path)
    if state is not None:
        ip = str(state["ip"])
        port = int(state.get("data_port") or DATA_PORT)
        hit = _udp_probe_one(ip, timeout=min(udp_timeout, LAST_KNOWN_TIMEOUT))
        if hit is not None:
            found_port, version = hit
            if persist:
                _persist(ip, found_port, HOW_LAST_KNOWN, version, state_path)
            return (ip, found_port, HOW_LAST_KNOWN)
        if _tcp_probe_one(ip, port, timeout=min(tcp_timeout,
                                                 LAST_KNOWN_TIMEOUT)):
            find_console.last_tcp_hints.append((ip, port))
            validated = _validate_tcp_candidate(
                ip, port, udp_timeout, tcp_timeout, frame_timeout)
            if validated is not None:
                _vport, version, _how = validated
                if persist:
                    _persist(ip, port, HOW_LAST_KNOWN, version,
                             state_path)
                return (ip, port, HOW_LAST_KNOWN)

    if hosts is None:
        hosts = local_hosts()
    hosts = [str(h) for h in hosts]
    # Do not re-sweep the dead last-known address in the sweep passes.
    if state is not None:
        hosts = [h for h in hosts if h != str(state["ip"])]

    # 2a. Unicast UDP probe sweep.
    hit = _udp_sweep(hosts, udp_timeout, udp_deadline)
    if hit is not None:
        ip, port, how, version = hit
        if persist:
            _persist(ip, port, how, version, state_path)
        return (ip, port, how)

    # 2b. TCP-connect sweep fallback (Spike #1 --probe semantics),
    #     demoted to HINTS under the identity rule: each hinted host
    #     gets a validation attempt (fresh UDP probe / CRC-valid WCF2
    #     frame wait, bounded by the remaining TCP deadline). Only a
    #     validated hint is returned or persisted; an unvalidated hint
    #     is recorded in last_tcp_hints and the pass moves on.
    tcp_end = time.monotonic() + tcp_deadline
    remaining = list(hosts)
    while remaining:
        hit = _tcp_sweep(remaining, data_port, tcp_timeout,
                         max(0.0, tcp_end - time.monotonic()))
        if hit is None:
            break
        ip, port, _how, _version = hit
        if (ip, port) not in find_console.last_tcp_hints:
            find_console.last_tcp_hints.append((ip, port))
        remaining = [h for h in remaining if h != ip]
        budget = tcp_end - time.monotonic()
        if budget <= 0:
            break
        validated = _validate_tcp_candidate(
            ip, port, udp_timeout, tcp_timeout,
            min(frame_timeout, budget))
        if validated is not None:
            found_port, version, how = validated
            if persist:
                _persist(ip, found_port, how, version, state_path)
            return (ip, found_port, how)

    # 3. Nothing proven. Manual entry (manual_entry) remains the floor.
    return None


find_console.last_tcp_hints = []
