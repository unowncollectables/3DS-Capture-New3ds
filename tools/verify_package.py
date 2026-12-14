#!/usr/bin/env python3
"""verify_package.py -- mechanical safety verifier for 3DS Capture packages.

Python 3 standard library ONLY. No pip, no third-party imports.

Nate's hard constraint (DESIGN.md section 0): SD-card only, zero NAND
writes, and removal is a complete delete-list. This tool mechanically
checks a test package against that constraint before it ever goes near
a console. It proves file-set facts only -- it does not (and cannot)
prove the shipped code performs no NAND writes at runtime; that stays a
code-audit obligation (DESIGN.md section 0.3).

Package shape (Test Package #1 onward): the package root holds two
plain-text files that are package metadata, NOT SD payload:

    PLACEMENT.txt   every file the package puts on the SD card, as
                    SD-relative paths, one per line.
    REMOVAL.txt     the delete-list: exactly what to delete to remove
                    the package completely.

Usage:
    python3 verify_package.py <package-dir-or-zip>
    python3 verify_package.py <package-dir-or-zip> --allow-extra 3ds-capture/capture.log
    python3 verify_package.py --selftest

Exit code 0 = PASS, 1 = FAIL (or usage error reported as FAIL).

Checks:
  (a) The set of files actually in the package (the SD-payload portion:
      every file except the root PLACEMENT.txt / REMOVAL.txt metadata)
      matches PLACEMENT.txt exactly -- nothing placed that is not
      listed, nothing listed that is not placed.
  (b) REMOVAL.txt is an exact mirror of PLACEMENT.txt, plus any
      runtime-created files the design declares (files created on the
      SD card at runtime, e.g. 3ds-capture/capture.log, which are not
      shipped but must be on the delete-list). Extra removal entries
      are allowed ONLY if declared, either:
        * on the command line:  --allow-extra <sd-relative-path>
          (repeatable), or
        * by the comment convention inside REMOVAL.txt, a line of the
          form:  # extra-allowed: <sd-relative-path>
      A declared extra that is missing from REMOVAL.txt is also a
      violation: a declared runtime file nobody deletes breaks the
      complete-removal property.
  (c) Every placed path (from PLACEMENT.txt, REMOVAL.txt, and the
      actual package files) is SD-relative and under an allowed root
      only:  3ds/ , luma/ , 3ds-capture/
      No absolute paths (POSIX-absolute beyond the SD-root notation,
      drive-letter, or UNC), no ".." escapes, no backslash separators,
      no empty or "." components.
      Notation note: a single leading "/" is the SD-root notation used
      throughout DESIGN.md (e.g. /3ds/...) and is normalised away before
      comparison; it is not treated as a host-absolute path.
  (d) No placed path, and no text-file content in the package,
      references NAND / system locations. The denylist is explicit
      below (DENY_SUBSTRINGS / DENY_REGEXES) and every hit is named in
      the report with the file (or manifest line) it was found in.

  Section 11.4 exception (DESIGN.md section 11.4; AUDIT-5 note N4):
  the bare-title-ID regex predates section 11.4, under which the
  loader serves our own sysmodule from a filename built from its own
  title ID. A 00040130... title-ID filename is therefore permitted
  ONLY when all of these hold:
    (a) it is a placed file (not just a text mention) at exactly
        luma/sysmodules/<TID>.cxi,
    (b) the TID is exactly our own module TID 00040130000caa02
        (case-insensitive on the filename), and
    (c) it is the package's single declared module file (the only
        luma/sysmodules/*.cxi placed, and the only one declared in
        PLACEMENT.txt).
  PLACEMENT.txt / REMOVAL.txt entries for that same path inherit the
  permission. Everything else the regex catches stays a violation:
  a stock sysmodule TID filename (e.g. 0004013000004002.cxi, the nfc
  shadow shape), any title-ID filename outside luma/sysmodules/, a
  second or different sysmodule TID, and any bare title ID in other
  text content all still FAIL.

  (g) PAYLOAD IDENTITY. If the package's complete placed payload
      file set exactly equals a declared package's file set in
      EXPECTED_PACKAGES (currently Test Packages #2, #5 and #6,
      transcribed from their audit/package records), every declared
      binary payload (.cxi / .3dsx) must hash (SHA-256) to the
      recorded audited hash. This closes the gap lane s6-cleanroom
      exposed (2026-12-13): the file-set checks PASSed a Package #6
      restage carrying the wrong (Shift 5 ladder) CXI. Packages
      whose file set matches no declared manifest are not
      identity-checked -- the manifest is explicit, not a heuristic.

Text files scanned for (d): files whose name ends in one of
TEXT_EXTENSIONS, plus PLACEMENT.txt and REMOVAL.txt themselves.
Binary payloads (.3dsx, .cxi, ...) are not content-scanned -- their
paths are.
"""

import argparse
import hashlib
import os
import re
import sys
import tempfile
import zipfile

ALLOWED_ROOTS = ("3ds", "luma", "3ds-capture")
METADATA_FILES = ("PLACEMENT.txt", "REMOVAL.txt")
TEXT_EXTENSIONS = (".txt", ".md", ".cfg", ".ini", ".json", ".xml",
                   ".log", ".csv", ".list")

# --- (d) denylist: explicit, and echoed in the report header ------------
DENY_SUBSTRINGS = [
    "nand",          # any NAND reference at all: nand, ctrnand, twlnand...
    "ctrnand",
    "twlnand",
    "firm0",
    "firm1",
    "boot9strap",
    "nintendo 3ds",  # the "Nintendo 3DS" title-install tree on SD
]
DENY_REGEXES = [
    # A path segment literally named "title" followed by a title-ID-shaped
    # segment (title-install layout, e.g. title/00040000.../...).
    (r"(^|/)title/[0-9a-f]{8,16}(/|$)", "title-install path (title/<title-id>)"),
    # A bare 16-hex-digit 3DS title ID (0004xxxx........) anywhere.
    (r"\b0004[0-9a-f]{12}\b", "title-ID-shaped string (0004...)"),
    # SD title-database / installed-title tree fragments.
    (r"(^|/)dbs(/|$)", "title database path (dbs/)"),
    (r"(^|/)extdata(/|$)", "extdata path"),
]
EXTRA_ALLOWED_RE = re.compile(r"^#\s*extra-allowed:\s*(\S+)\s*$",
                              re.IGNORECASE)

# --- (d) section 11.4 exception: our own sysmodule TID filename -----
# DESIGN.md section 11.4 mandates that the loader serve our capture
# sysmodule from luma/sysmodules/00040130000CAA02.cxi -- a filename
# built from our OWN title ID 00040130000caa02. AUDIT-5 note N4
# records that the bare-title-ID regex in DENY_REGEXES (written
# before section 11.4 existed, when any title-ID-shaped filename
# meant a title-install path) false-positives on that mandated
# filename. The exception is narrow: it applies only when (a) the
# file is actually placed at exactly OWN_MODULE_PATH, (b) the TID
# is exactly OWN_MODULE_TID (case-insensitive on the filename), and
# (c) it is the package's single declared module file. See
# own_module_exception_eligible() and deny_hits(). Every other
# title-ID hit -- a stock sysmodule TID, a title-ID filename
# outside luma/sysmodules/, a second sysmodule TID, or a bare
# title ID in other text content -- remains a violation.
OWN_MODULE_TID = "00040130000caa02"
OWN_MODULE_PATH = "luma/sysmodules/" + OWN_MODULE_TID + ".cxi"
BARE_TITLE_ID_PATTERN = r"\b0004[0-9a-f]{12}\b"


# ------------------------------------------------------------ path utils

def normalise(raw):
    """Normalise one manifest path for comparison.

    Strips surrounding whitespace and a single leading "/" (SD-root
    notation). Returns the normalised posix-style relative path.
    """
    p = raw.strip()
    if p.startswith("/"):
        p = p[1:]
    return p


def path_violations(raw, source):
    """Check (c) for one raw manifest path. Returns violation strings."""
    out = []
    p = raw.strip()
    if not p:
        out.append(f"{source}: empty path entry")
        return out
    if "\\" in p:
        out.append(f"{source}: backslash separator in path: {raw!r}")
    if re.match(r"^[A-Za-z]:", p) or p.startswith("//"):
        out.append(f"{source}: absolute path (drive/UNC): {raw!r}")
        return out
    norm = normalise(p)
    parts = norm.split("/")
    if any(part == ".." for part in parts):
        out.append(f"{source}: '..' escape in path: {raw!r}")
    if any(part in ("", ".") for part in parts):
        out.append(f"{source}: empty or '.' component in path: {raw!r}")
    if parts and parts[0] not in ALLOWED_ROOTS:
        out.append(
            f"{source}: path not under an allowed root "
            f"({', '.join(r + '/' for r in ALLOWED_ROOTS)}): {raw!r}")
    return out


def deny_hits(text, exempt_own_module=False):
    """Return denylist labels hit by `text` (check (d)).

    `exempt_own_module` implements the DESIGN section 11.4 exception
    (AUDIT-5 note N4) for the bare-title-ID regex only: the caller
    sets it solely for a string that IS exactly OWN_MODULE_PATH (a
    placed path, or a PLACEMENT.txt / REMOVAL.txt entry for that
    same path) in a package where
    own_module_exception_eligible() holds. Even then, the regex hit
    is suppressed only if every bare title ID in the text is our own
    TID -- a string naming any other title ID still fails. No other
    denylist entry is ever exempted, and ordinary text content is
    always scanned without the exemption (a text mention alone
    earns nothing).
    """
    low = text.lower()
    hits = [f"denied string {s!r}" for s in DENY_SUBSTRINGS if s in low]
    for pattern, label in DENY_REGEXES:
        if not re.search(pattern, low):
            continue
        if exempt_own_module and pattern == BARE_TITLE_ID_PATTERN:
            found = re.findall(BARE_TITLE_ID_PATTERN, low)
            if found and all(tid == OWN_MODULE_TID for tid in found):
                continue  # the section 11.4 shape, not a title install
        hits.append(f"denied pattern: {label}")
    return hits


def own_module_exception_eligible(files, contents):
    """True iff the DESIGN section 11.4 exception conditions hold.

    (a) a file is actually placed at exactly OWN_MODULE_PATH;
    (b) its TID is exactly OWN_MODULE_TID (the path comparison is
        case-insensitive, matching the case-insensitive filename
        rule); and
    (c) it is the package's single declared module file: the only
        luma/sysmodules/*.cxi among the placed files AND the only
        one declared in PLACEMENT.txt. A stock TID filename, a
        second sysmodule TID, or a module that is listed but not
        placed (or placed but not declared) makes this False, and
        the bare-title-ID regex then applies with full force.
    """
    payload = {f for f in files if f not in METADATA_FILES}
    placed_modules = sorted(
        f.lower() for f in payload
        if f.lower().startswith("luma/sysmodules/")
        and f.lower().endswith(".cxi"))
    if placed_modules != [OWN_MODULE_PATH]:
        return False
    data = contents.get("PLACEMENT.txt")
    if data is None:
        return False
    declared_modules = []
    for line in data.decode("utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        norm = normalise(stripped).lower()
        if norm.startswith("luma/sysmodules/") and norm.endswith(".cxi"):
            declared_modules.append(norm)
    return declared_modules == [OWN_MODULE_PATH]


# --- (g) payload identity: declared expected-hash manifest --------
# The file-set checks (a)-(f) cannot catch a wrong-but-well-formed
# payload: on 2026-12-13 lane s6-cleanroom restaged Package #6 per
# BUILDING.md and both verifiers PASSed a package carrying the
# Shift 5 ladder CXI (e8e586b0...) instead of the audited CXI
# (b3255011...). Check (g) is the identity gate for that gap.
# It is narrow and explicit -- NOT a heuristic:
#   * EXPECTED_PACKAGES below is a declared manifest, transcribed
#     from the packages' own audit/package records (sources named
#     per package). No hash is guessed or derived at runtime.
#   * The check fires ONLY when a package's complete placed payload
#     file set (every non-metadata file) exactly equals a declared
#     package's file set. That exact-set match is what identifies
#     the package; packages whose file set matches no declared
#     manifest (e.g. the selftest fixtures, future packages) are
#     not identity-checked until a manifest is declared for them.
#   * When it fires, every declared payload file's SHA-256 must
#     equal the recorded audited hash; any mismatch is a named
#     (g) payload-identity violation naming the package, the file,
#     the actual hash, and the expected hash.
# Only binary payloads (.cxi / .3dsx) carry declared hashes: they
# are the payloads whose identity the audit records certify and
# the ones a restage can silently swap. Text payloads (config.txt)
# are content-scanned under (d) and are part of the identifying
# file set, but no hash is declared for them.
EXPECTED_PACKAGES = {
    # Test Package #2 -- spike2-full .3dsx dd9df11b...
    # Sources: BUILDING.md sections 5/9.2; test-package-2/RE-STAGED.md
    # (2026-12-11 LOGFIX restage, verifier-PASSed on dir and zip).
    "test-package-2": {
        "files": frozenset({
            "3ds/witnesscast-spike2-full/witnesscast-spike2-full.3dsx",
        }),
        "payload_sha256": {
            "3ds/witnesscast-spike2-full/witnesscast-spike2-full.3dsx":
                "dd9df11b37e81009ed0fbd57471f1b9fa90d0e81a9e186bc57bd6eb1d86ed497",
        },
    },
    # Test Package #5 -- probe2 app vehicle af409f88...
    # Sources: test-package-5/PACKAGE-5.md contents table (zip payload
    # hash-compared MATCH against lanes/s3-probe2/probe2.3dsx, itself
    # certified in PROBE2-IMPL.md section 1 / AUDIT-4); BUILDING.md
    # sections 4A/9.4.
    "test-package-5": {
        "files": frozenset({
            "3ds/probe2/probe2.3dsx",
            "3ds-capture/config.txt",
        }),
        "payload_sha256": {
            "3ds/probe2/probe2.3dsx":
                "af409f8883d2d9a06c20e0e25ac76287ab34f43dd7dce63ba0f48a3a785d5642",
        },
    },
    # Test Package #6 -- audited S4-MOD2 module CXI b3255011... plus
    # the Option B launcher f238731a...
    # Sources: test-package-6/PACKAGE-6.md contents table (zip payloads
    # hash-compared MATCH against the AUDIT-5-audited artifacts);
    # BUILDING.md sections 4/5A/9.5.
    "test-package-6": {
        "files": frozenset({
            "luma/sysmodules/00040130000CAA02.cxi",
            "3ds/3dscapture-launcher/3dscapture-launcher.3dsx",
            "3ds-capture/config.txt",
        }),
        "payload_sha256": {
            "luma/sysmodules/00040130000CAA02.cxi":
                "b32550117699e384c92669466c02a934c7416e093d257eb499f486c270c79da5",
            "3ds/3dscapture-launcher/3dscapture-launcher.3dsx":
                "f238731a96f0eefb164cafa03b4badf84f09599a4f85331e8f33e57f31b30d05",
        },
    },
}


def payload_identity_violations(payload_files, payload_hashes):
    """Check (g): declared expected-hash manifest, exact-set keyed.

    payload_files: set of placed payload paths (non-metadata).
    payload_hashes: {path: sha256 hex} for the placed payload files.
    Returns violation strings; empty when no declared manifest's
    file set matches exactly, or when every declared hash matches.
    """
    out = []
    for pkg_name, manifest in sorted(EXPECTED_PACKAGES.items()):
        if set(payload_files) != set(manifest["files"]):
            continue
        for rel, expected in sorted(manifest["payload_sha256"].items()):
            actual = payload_hashes.get(rel)
            if actual is None:
                out.append(
                    f"(g) payload-identity: {pkg_name} payload file "
                    f"has no readable hash to compare: {rel!r}")
            elif actual != expected:
                out.append(
                    f"(g) payload-identity mismatch: {pkg_name} file "
                    f"{rel!r} sha256 is {actual}, expected the audited "
                    f"payload sha256 {expected}")
    return out

# --------------------------------------------------------- package input

def load_package(path):
    """Return (files, contents) for a package dir or .zip.

    files: set of posix-style relative paths of every file in the
    package. contents: {path: bytes} for files we may need to read
    (manifests and text files only). payload_hashes: {path: sha256
    hex} for every non-metadata file (check (g)).
    """
    files = set()
    contents = {}
    payload_hashes = {}
    if os.path.isdir(path):
        for root, _dirs, names in os.walk(path):
            for name in names:
                full = os.path.join(root, name)
                rel = os.path.relpath(full, path).replace(os.sep, "/")
                files.add(rel)
                with open(full, "rb") as fh:
                    data = fh.read()
                if rel not in METADATA_FILES:
                    payload_hashes[rel] = hashlib.sha256(data).hexdigest()
                if _wanted(rel):
                    contents[rel] = data
    elif zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                rel = info.filename.replace("\\", "/")
                files.add(rel)
                data = zf.read(info.filename)
                if rel not in METADATA_FILES:
                    payload_hashes[rel] = hashlib.sha256(data).hexdigest()
                if _wanted(rel):
                    contents[rel] = data
    else:
        raise ValueError(f"not a directory or .zip file: {path}")
    return files, contents, payload_hashes


def _wanted(rel):
    base = rel.rsplit("/", 1)[-1]
    return base in METADATA_FILES or rel.lower().endswith(TEXT_EXTENSIONS)


def parse_manifest(data, source, violations,
                   own_module_eligible=False):
    """Parse PLACEMENT.txt / REMOVAL.txt bytes.

    Returns (entries, declared_extras): entries is the list of
    normalised paths (comments and blanks skipped); declared_extras is
    the list of normalised paths declared via '# extra-allowed:' lines.
    Manifest lines are also run through checks (c) and (d).
    """
    entries, extras = [], []
    text = data.decode("utf-8", errors="replace")
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        m = EXTRA_ALLOWED_RE.match(stripped)
        if m:
            extras.append(normalise(m.group(1)))
            continue
        if stripped.startswith("#"):
            continue
        where = f"{source}:{lineno}"
        violations.extend(path_violations(stripped, where))
        # PLACEMENT.txt / REMOVAL.txt entries for the section 11.4
        # module path inherit the exception (DESIGN 11.4; AUDIT-5
        # N4) -- only for that exact path, and only when the
        # package-level conditions in
        # own_module_exception_eligible() hold.
        exempt = (own_module_eligible
                  and normalise(stripped).lower() == OWN_MODULE_PATH)
        for hit in deny_hits(stripped, exempt_own_module=exempt):
            violations.append(f"{where}: path references a denied "
                              f"location ({hit}): {stripped!r}")
        entries.append(normalise(stripped))
    return entries, extras


# -------------------------------------------------------------- verifier

def verify(package_path, allow_extra=()):
    """Run all checks. Returns (ok, report_lines)."""
    violations = []
    try:
        files, contents, payload_hashes = load_package(package_path)
    except (ValueError, OSError, zipfile.BadZipFile) as exc:
        return False, [f"FAIL: cannot read package: {exc}"]

    for meta in METADATA_FILES:
        if meta not in files:
            violations.append(f"missing required package-root file: {meta}")
    if violations:
        return False, _report(package_path, violations, files)

    own_module_eligible = own_module_exception_eligible(files, contents)
    placement_list, placement_extras = parse_manifest(
        contents.get("PLACEMENT.txt", b""), "PLACEMENT.txt", violations,
        own_module_eligible=own_module_eligible)
    removal_list, removal_extras = parse_manifest(
        contents.get("REMOVAL.txt", b""), "REMOVAL.txt", violations,
        own_module_eligible=own_module_eligible)

    for label, lst in (("PLACEMENT.txt", placement_list),
                       ("REMOVAL.txt", removal_list)):
        seen = set()
        for entry in lst:
            if entry in seen:
                violations.append(f"{label}: duplicate entry: {entry!r}")
            seen.add(entry)
    placement, removal = set(placement_list), set(removal_list)

    # (a) actual SD payload vs PLACEMENT.txt
    payload = {f for f in files if f not in METADATA_FILES}
    for f in sorted(payload):
        # Actual on-disk paths are relative by construction; still run
        # the root check so a stray top-level folder is named here too.
        if f.split("/")[0] not in ALLOWED_ROOTS:
            violations.append(
                f"package file not under an allowed root: {f!r}")
    for f in sorted(payload - placement):
        violations.append(
            f"placed but NOT listed in PLACEMENT.txt: {f!r}")
    for f in sorted(placement - payload):
        violations.append(
            f"listed in PLACEMENT.txt but NOT in the package: {f!r}")

    # (b) REMOVAL.txt == PLACEMENT.txt + declared extras
    declared_extras = {normalise(e) for e in allow_extra}
    declared_extras |= set(placement_extras) | set(removal_extras)
    for extra in sorted(declared_extras):
        violations.extend(path_violations(extra, "--allow-extra / "
                                                 "'# extra-allowed:'"))
    expected_removal = placement | declared_extras
    for f in sorted(removal - expected_removal):
        violations.append(
            f"in REMOVAL.txt but neither in PLACEMENT.txt nor declared "
            f"as an allowed extra: {f!r}")
    for f in sorted(expected_removal - removal):
        if f in declared_extras and f not in placement:
            violations.append(
                f"declared extra missing from REMOVAL.txt "
                f"(runtime file would survive removal): {f!r}")
        else:
            violations.append(
                f"in PLACEMENT.txt but missing from REMOVAL.txt "
                f"(file would survive removal): {f!r}")

    # (d) denied references in placed paths and text-file contents
    for f in sorted(payload):
        # The placed section 11.4 module file itself is the one
        # path the exception covers (DESIGN 11.4; AUDIT-5 N4).
        exempt = (own_module_eligible and f.lower() == OWN_MODULE_PATH)
        for hit in deny_hits(f, exempt_own_module=exempt):
            violations.append(
                f"placed path references a denied location ({hit}): {f!r}")
    for rel in sorted(contents):
        if rel in METADATA_FILES:
            continue  # manifest lines were already scanned line-by-line
        text = contents[rel].decode("utf-8", errors="replace")
        for hit in deny_hits(text):
            violations.append(
                f"text file content references a denied location "
                f"({hit}): {rel!r}")

    # (g) payload identity: declared expected-hash manifest,
    # exact placed-file-set keyed (see EXPECTED_PACKAGES).
    violations.extend(payload_identity_violations(payload,
                                                  payload_hashes))

    return not violations, _report(package_path, violations, files,
                                   placement, removal, declared_extras)


def _report(package_path, violations, files, placement=None, removal=None,
            extras=None):
    lines = [
        f"Package: {package_path}",
        f"Allowed roots: {', '.join(r + '/' for r in ALLOWED_ROOTS)}",
        "Denylist (paths + text content): "
        + ", ".join(repr(s) for s in DENY_SUBSTRINGS)
        + "; " + "; ".join(label for _p, label in DENY_REGEXES),
        "Payload identity (check (g)): declared expected SHA-256 "
        "manifests for "
        + ", ".join(sorted(EXPECTED_PACKAGES))
        + " (exact placed-file-set match only)",
        f"Files in package: {len(files)}"
        + (f" (placed per PLACEMENT.txt: {len(placement)}, "
           f"delete-list entries: {len(removal)}, "
           f"declared extras: {sorted(extras) if extras else []})"
           if placement is not None else ""),
    ]
    if violations:
        lines.append(f"FAIL -- {len(violations)} violation(s):")
        lines.extend(f"  - {v}" for v in violations)
    else:
        lines.append("PASS -- package matches PLACEMENT.txt exactly, "
                     "REMOVAL.txt is a complete mirror (plus declared "
                     "extras), all paths are SD-relative under allowed "
                     "roots, and no denied NAND/system reference was "
                     "found.")
    return lines


# -------------------------------------------------------------- selftest

def _write(root, rel, data):
    full = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    with open(full, mode) as fh:
        fh.write(data)


def _clean_fixture(root):
    _write(root, "3ds/witnesscast-spike/witnesscast-spike.3dsx",
           b"\x7fELF-fake-spike-binary")
    _write(root, "3ds-capture/config.txt",
           "port=39733\nlog=on\n")
    _write(root, "PLACEMENT.txt",
           "3ds/witnesscast-spike/witnesscast-spike.3dsx\n"
           "3ds-capture/config.txt\n")
    _write(root, "REMOVAL.txt",
           "# extra-allowed: 3ds-capture/capture.log\n"
           "3ds/witnesscast-spike/witnesscast-spike.3dsx\n"
           "3ds-capture/config.txt\n"
           "3ds-capture/capture.log\n")


def _bad_fixture(root):
    # One planted violation of each class:
    #  (a) placed-but-unlisted + listed-but-missing
    #  (b) REMOVAL missing a placed file + undeclared extra in REMOVAL
    #  (c) disallowed root + '..' escape + absolute path
    #  (d) denied string in a path, and in text-file content
    _write(root, "3ds/ok/file.txt", "this file mentions ctrnand\n")
    _write(root, "other/bad.txt", "clean content\n")
    _write(root, "3ds/evil/unlisted.txt", "clean content\n")
    _write(root, "PLACEMENT.txt",
           "3ds/ok/file.txt\n"
           "other/bad.txt\n"
           "3ds/ghost/missing.txt\n"
           "../escape.txt\n"
           "C:/absolute.txt\n"
           "3ds/bad/firm0.bin.txt\n")
    _write(root, "REMOVAL.txt",
           "3ds/ok/file.txt\n"
           "3ds/undeclared/extra.txt\n")


def _tid_module_fixture(root, placed):
    # Section 11.4 exception fixtures: a sysmodule package whose
    # module file(s) are given by `placed` (plus the config file).
    # REMOVAL mirrors placement plus the declared capture.log extra,
    # so the ONLY check that can fail these fixtures is the
    # bare-title-ID rule and its section 11.4 exception.
    for rel in placed:
        data = (b"\x00CXIFAKE\x00hello module\x00"
                if rel.lower().endswith((".cxi", ".3dsx"))
                else "port=39733\nlog=on\n")
        _write(root, rel, data)
    _write(root, "PLACEMENT.txt",
           "".join(p + "\n" for p in placed))
    _write(root, "REMOVAL.txt",
           "# extra-allowed: 3ds-capture/capture.log\n"
           + "".join(p + "\n" for p in placed)
           + "3ds-capture/capture.log\n")



def _wrong_payload_fixture(root):
    # (g) a Package #6-shaped package (exact #6 payload file set,
    # conforming manifests, declared runtime extras) whose module
    # CXI and launcher are NOT the audited payloads -- the
    # s6-cleanroom failure shape in miniature. Every other check
    # passes on it; only (g) can fail it.
    _write(root, "luma/sysmodules/00040130000CAA02.cxi",
           b"\x00CXIFAKE\x00wrong payload, not the audited module\x00")
    _write(root, "3ds/3dscapture-launcher/3dscapture-launcher.3dsx",
           b"\x7fELF-fake-launcher-not-the-audited-one")
    _write(root, "3ds-capture/config.txt",
           "port=39733\nlog=on\n")
    _write(root, "PLACEMENT.txt",
           "luma/sysmodules/00040130000CAA02.cxi\n"
           "3ds/3dscapture-launcher/3dscapture-launcher.3dsx\n"
           "3ds-capture/config.txt\n")
    _write(root, "REMOVAL.txt",
           "# extra-allowed: 3ds-capture/capture.log\n"
           "# extra-allowed: 3ds/3dscapture-launcher/launcher.log\n"
           "luma/sysmodules/00040130000CAA02.cxi\n"
           "3ds/3dscapture-launcher/3dscapture-launcher.3dsx\n"
           "3ds-capture/config.txt\n"
           "3ds-capture/capture.log\n"
           "3ds/3dscapture-launcher/launcher.log\n")

def selftest():
    """Build clean + planted-violation fixtures; verify expectations.

    Clean fixture must PASS; bad fixture must FAIL with at least one
    named violation of each class (a)-(d). Prints PASS/FAIL, returns 0/1.
    Fixtures are ephemeral (temp dir, deleted on exit) -- nothing here
    needs to persist; the recorded result is this output.
    """
    failures = []
    with tempfile.TemporaryDirectory(prefix="verify-package-selftest-") \
            as scratch:
        clean = os.path.join(scratch, "clean")
        bad = os.path.join(scratch, "bad")
        os.makedirs(clean)
        os.makedirs(bad)
        _clean_fixture(clean)
        _bad_fixture(bad)

        ok_clean, report_clean = verify(clean)
        print("--- selftest fixture: clean package ---")
        print("\n".join(report_clean))
        if not ok_clean:
            failures.append("clean fixture was expected to PASS but FAILED")

        ok_bad, report_bad = verify(bad)
        print("--- selftest fixture: planted-violation package ---")
        print("\n".join(report_bad))
        if ok_bad:
            failures.append("bad fixture was expected to FAIL but PASSED")
        joined = "\n".join(report_bad)
        expectations = {
            "(a) placed-but-unlisted": "placed but NOT listed",
            "(a) listed-but-missing": "listed in PLACEMENT.txt but NOT",
            "(b) removal-missing": "missing from REMOVAL.txt",
            "(b) undeclared-extra": "neither in PLACEMENT.txt nor declared",
            "(c) disallowed-root": "not under an allowed root",
            "(c) dotdot-escape": "'..' escape",
            "(c) absolute-path": "absolute path",
            "(d) denied-in-path": "denied string 'firm0'",
            "(d) denied-in-content": "denied string 'ctrnand'",
        }
        for label, needle in expectations.items():
            if needle not in joined:
                failures.append(
                    f"bad fixture: expected a named violation for "
                    f"{label} (looking for {needle!r})")

        # Also exercise the .zip input path against the clean fixture.
        zip_path = os.path.join(scratch, "clean.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            for root, _dirs, names in os.walk(clean):
                for name in names:
                    full = os.path.join(root, name)
                    zf.write(full, os.path.relpath(full, clean))
        ok_zip, _report_zip = verify(zip_path)
        print(f"--- selftest fixture: clean package as .zip -> "
              f"{'PASS' if ok_zip else 'FAIL'} ---")
        if not ok_zip:
            failures.append("clean .zip fixture was expected to PASS")


        # ---- (g) payload identity: a Package #6-shaped package ----
        # ---- carrying the wrong payloads must FAIL on (g) alone ----
        wrongp = os.path.join(scratch, "wrongpayload")
        os.makedirs(wrongp)
        _wrong_payload_fixture(wrongp)
        ok_wp, rep_wp = verify(wrongp)
        print("--- selftest fixture: wrongpayload (Package #6 shape, "
              "wrong payloads) ---")
        print("\n".join(rep_wp))
        if ok_wp:
            failures.append("(g) wrong-payload fixture was expected "
                            "to FAIL but PASSED")
        joined_wp = "\n".join(rep_wp)
        for needle in ("(g) payload-identity mismatch",
                       "test-package-6",
                       "luma/sysmodules/00040130000CAA02.cxi",
                       "b32550117699e384c92669466c02a934c7416e093d257eb499f486c270c79da5",
                       "3ds/3dscapture-launcher/3dscapture-launcher.3dsx",
                       "f238731a96f0eefb164cafa03b4badf84f09599a4f85331e8f33e57f31b30d05"):
            if needle not in joined_wp:
                failures.append(
                    f"(g) wrong-payload fixture: expected a named "
                    f"violation containing {needle!r}")

        # ---- section 11.4 exception fixtures (DESIGN 11.4; ----
        # ---- AUDIT-5 N4): own TID passes, all neighbours fail ----
        s114_cases = {
            "s114good": (
                ["luma/sysmodules/00040130000CAA02.cxi",
                 "3ds-capture/config.txt"], True),
            "s114nfc": (
                ["luma/sysmodules/0004013000004002.cxi",
                 "3ds-capture/config.txt"], False),
            "s114extra": (
                ["luma/sysmodules/00040130000CAA02.cxi",
                 "3ds-capture/config.txt",
                 "3ds/extra/00040130000caa02.cxi"], False),
            "s114second": (
                ["luma/sysmodules/00040130000CAA02.cxi",
                 "luma/sysmodules/0004013000004002.cxi",
                 "3ds-capture/config.txt"], False),
        }
        for name, (placed, expect_ok) in s114_cases.items():
            path = os.path.join(scratch, name)
            os.makedirs(path)
            _tid_module_fixture(path, placed)
            ok_case, rep_case = verify(path)
            print(f"--- selftest fixture: {name} ---")
            print("\n".join(rep_case))
            if ok_case != expect_ok:
                failures.append(
                    f"section 11.4 fixture {name}: expected "
                    f"{'PASS' if expect_ok else 'FAIL'} but got "
                    f"{'PASS' if ok_case else 'FAIL'}")
            if not expect_ok and "title-ID-shaped" not in \
                    "\n".join(rep_case):
                failures.append(
                    f"section 11.4 fixture {name}: expected a named "
                    f"bare-title-ID violation")

    if failures:
        for f in failures:
            print(f"FAIL selftest: {f}")
        return 1
    print("PASS selftest: (g) wrong-payload (Package #6 shape) "
          "fixture FAILs with named payload-identity violations; "
          "clean fixture PASS (dir and .zip), "
          "planted-violation fixture FAIL with every violation class "
          "(a)-(d) named; section 11.4 exception: own-TID sysmodule "
          "fixture PASSes, stock-TID / extra-TID-file / second-TID "
          "fixtures FAIL")
    return 0


# ------------------------------------------------------------------- cli

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Mechanically verify a 3DS Capture test package "
                    "against the SD-card-only safety constraint.")
    ap.add_argument("package", nargs="?",
                    help="package directory or .zip file")
    ap.add_argument("--allow-extra", action="append", default=[],
                    metavar="SD_PATH",
                    help="declare a runtime-created file allowed in "
                         "REMOVAL.txt beyond PLACEMENT.txt "
                         "(repeatable)")
    ap.add_argument("--selftest", action="store_true",
                    help="build clean/planted fixtures and verify the "
                         "verifier itself, then exit")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if not args.package:
        ap.print_usage(sys.stderr)
        print("FAIL: a package directory or .zip is required",
              file=sys.stderr)
        return 1
    ok, report = verify(args.package, allow_extra=args.allow_extra)
    print("\n".join(report))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
