#!/usr/bin/env python3
"""probe_client.py -- HOST-ONLY Python prober for SPIKE #2 proof.

Sends WCFP discovery probes to a responder (host harness or, later, the
console) at 127.0.0.1:39734 and verifies the response field-by-field:

  response = "WCFP!" (5) + nonce echo (4) + TCP port LE uint16 (2)
             + protocol version (1)                      = 12 bytes

Cases:
  1. valid probe, nonce A -> full field-by-field verification
  2. valid probe, nonce B (different) -> nonce echo must follow B
     (proves the echo is the request's nonce, not a constant, and that
     a response carrying the WRONG nonce would be caught by case 1/2's
     exact-equality checks)
  3. malformed: wrong magic "WCFX?" + nonce -> must be IGNORED (no reply)
  4. malformed: truncated "WCFP?" with no nonce -> must be IGNORED
  5. malformed: oversized valid-magic packet (13 bytes) -> IGNORED

Exit code 0 iff every case passes. Python 3 standard library only.
"""
import socket
import struct
import sys

HOST, PORT = "127.0.0.1", 39734
TCP_PORT_EXPECTED = 39733
VERSION_EXPECTED = 1
TIMEOUT = 0.6

failures = []


def check(name, cond, detail=""):
    print(f"{'PASS' if cond else 'FAIL'} {name} {detail}".rstrip())
    if not cond:
        failures.append(name)


def probe(payload):
    # Connected UDP: this sandbox blocks unconnected sendto() (EPERM),
    # and connect() has a useful side effect -- recv() then only accepts
    # datagrams from 127.0.0.1:39734 exactly, so a response arriving at
    # all also proves the responder replied from the pinned UDP port.
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(TIMEOUT)
    try:
        s.connect((HOST, PORT))
        s.send(payload)
        return s.recv(64)
    except (socket.timeout, ConnectionRefusedError):
        return None
    finally:
        s.close()


def valid_case(label, nonce):
    resp = probe(b"WCFP?" + nonce)
    check(f"{label}: response received", resp is not None)
    if resp is None:
        return
    print(f"     raw response ({len(resp)} bytes): {resp!r} hex={resp.hex()}")
    check(f"{label}: length == 12", len(resp) == 12, f"(got {len(resp)})")
    check(f"{label}: magic == 'WCFP!'", resp[0:5] == b"WCFP!", f"(got {resp[0:5]!r})")
    check(f"{label}: nonce echo == sent nonce", resp[5:9] == nonce,
          f"(sent {nonce.hex()}, got {resp[5:9].hex()})")
    port = struct.unpack("<H", resp[9:11])[0]
    check(f"{label}: TCP port LE == {TCP_PORT_EXPECTED}", port == TCP_PORT_EXPECTED,
          f"(bytes {resp[9:11].hex()}, decoded {port})")
    check(f"{label}: protocol version == {VERSION_EXPECTED}", resp[11] == VERSION_EXPECTED,
          f"(got {resp[11]})")


def ignored_case(label, payload):
    resp = probe(payload)
    check(f"{label}: ignored (no response within {TIMEOUT}s)", resp is None,
          f"(got {resp!r})" if resp is not None else "")


def main():
    valid_case("case1-valid-nonce-A", bytes([0x01, 0x02, 0x03, 0x04]))
    valid_case("case2-valid-nonce-B", bytes([0xDE, 0xAD, 0xBE, 0xEF]))
    ignored_case("case3-wrong-magic", b"WCFX?" + bytes([0x01, 0x02, 0x03, 0x04]))
    ignored_case("case4-truncated-no-nonce", b"WCFP?")
    ignored_case("case5-oversized", b"WCFP?" + bytes([0x01, 0x02, 0x03, 0x04]) + b"XXXX")
    if failures:
        print(f"RESULT FAIL failures={failures}")
        return 1
    print("RESULT PASS all discovery-probe cases passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
