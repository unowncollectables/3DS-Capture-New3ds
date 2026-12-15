#!/usr/bin/env python3
"""Package only committed Witness sources and setup files for Windows."""
from pathlib import Path
import subprocess
import sys
import zipfile

root = Path(__file__).resolve().parents[1]
allowed_ext = {".bat", ".ico", ".json", ".md", ".png", ".ps1", ".py", ".pyw"}
tracked = subprocess.check_output(
    ["git", "-C", str(root), "ls-tree", "-r", "--name-only", "-z", "HEAD", "witness"]
).decode().rstrip("\0").split("\0")
members = ["LICENSE", "requirements.txt", "README.md", "tools/parse_capture_log.py"]
for file in tracked:
    path = Path(file)
    if not file or path.parent != Path("witness") or path.suffix.lower() not in allowed_ext:
        raise SystemExit(f"Review unexpected Witness file: {file!r}")
    if path.suffix.lower() == ".json" and path.name != "settings.example.json":
        raise SystemExit(f"Refusing to package a non-example settings file: {file}")
    members.append(file)
out = Path(sys.argv[1])
with zipfile.ZipFile(out, "x") as z:
    for name in sorted(members):
        p = root / name
        if p.is_symlink() or not p.is_file():
            raise SystemExit(f"Not a regular file: {name}")
        data = subprocess.check_output(["git", "-C", str(root), "show", "HEAD:" + name])
        if p.read_bytes() != data:
            raise SystemExit(f"Working file differs from the release commit: {name}")
        info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        z.writestr(info, data)
with zipfile.ZipFile(out) as z:
    assert z.testzip() is None and "witness/INSTALL-CAPTURE.bat" in z.namelist()
    assert "witness/wplayer.py" in z.namelist() and "witness/witness-index.json" not in z.namelist()
print(f"{out.name}: verified {len(members)} tracked files")
