#!/usr/bin/env python3
"""THE WITNESS -- logo generator (build tool, not part of the app).

Draws the programme mark programmatically -- original geometric
work, no assets: an eye over a horizon. Two concentric broken
rings (outer breaks at the top, inner at the bottom) around an
iris and pupil, floating over a horizon line with a faint
reflection line under it. Rings wear the programme's gold ->
orange vertical gradient; the horizon is ink-white.

Pure stdlib: shapes are rasterised from signed-distance fields
on a 1024 master and box-downsampled, PNGs are written with
zlib/struct, and the .ico is a PNG-embedded multi-size icon.
Re-run this if the mark ever changes; the outputs (logo.png,
witness.ico) are what the app and the shortcuts actually use.
"""

import math
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
MASTER = 1024

GOLD = (255, 208, 46)      # #FFD02E -- programme accent
ORANGE = (255, 140, 20)    # #FF8C14 -- accent 2
INK = (245, 238, 228)      # #F5EEE4 -- primary text ink
DIM = (168, 148, 138)      # #A8948A -- secondary ink
DARK = (16, 15, 18)        # #100F12 -- app background / pupil
GLINT = (255, 246, 216)    # warm white glint


def _lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def _angdiff(a, b):
    d = (a - b) % (2.0 * math.pi)
    return d - 2.0 * math.pi if d > math.pi else d


def _coverage(dist, aa):
    """Signed distance (negative inside) -> alpha 0..1."""
    if dist <= -aa:
        return 1.0
    if dist >= aa:
        return 0.0
    return 0.5 - dist / (2.0 * aa)


def render(size_from_master):
    """Rasterise the master RGBA buffer (list of bytearray rows)."""
    n = MASTER
    aa = 1.6 / n                      # AA band in unit coords
    cx, cy = 0.5, 0.435               # eye centre
    r_out, r_in = 0.335, 0.232        # ring radii
    ring_hw = 0.030                   # ring half-thickness
    r_iris, r_pupil = 0.148, 0.072
    glint_c = (cx - 0.048, cy - 0.052)
    r_glint = 0.021
    hz_y, hz_hw = 0.795, 0.009        # horizon line centre / half-thick
    hz_x0, hz_x1 = 0.10, 0.90
    rf_y, rf_hw = 0.852, 0.006        # reflection line
    rf_x0, rf_x1 = 0.24, 0.76
    gap_out = math.radians(27)        # outer break, at the top
    gap_in = math.radians(21)         # inner break, at the bottom
    top, bot = cy - r_out, cy + r_out  # gradient span
    rows = []
    for py in range(n):
        y = (py + 0.5) / n
        row = bytearray(n * 4)
        grad = _lerp(GOLD, ORANGE, min(1.0, max(0.0, (y - top) / (bot - top))))
        dy = y - cy
        for px in range(n):
            x = (px + 0.5) / n
            dx = x - cx
            r = math.hypot(dx, dy)
            # start transparent; paint shapes back to front with
            # straight-alpha source-over (each new shape lands OVER
            # what is already there and dims it by 1 - alpha)
            cr = cg = cb = ca = 0.0

            def over(color, alpha):
                nonlocal cr, cg, cb, ca
                if alpha <= 0.0:
                    return
                cr = color[0] * alpha + cr * (1.0 - alpha)
                cg = color[1] * alpha + cg * (1.0 - alpha)
                cb = color[2] * alpha + cb * (1.0 - alpha)
                ca = alpha + ca * (1.0 - alpha)

            # horizon + reflection (behind the eye)
            d = max(abs(y - hz_y) - hz_hw,
                    max(hz_x0 - x, x - hz_x1))
            over(INK, _coverage(d, aa))
            d = max(abs(y - rf_y) - rf_hw,
                    max(rf_x0 - x, x - rf_x1))
            over(DIM, 0.55 * _coverage(d, aa))
            # rings (angle only matters near the annuli)
            if r_in - ring_hw - 2 * aa < r < r_out + ring_hw + 2 * aa:
                theta = math.atan2(dy, dx)
                d = abs(r - r_out) - ring_hw
                if abs(_angdiff(theta, -math.pi / 2.0)) < gap_out:
                    d = 1.0  # inside the break: no ring
                over(grad, _coverage(d, aa))
                d = abs(r - r_in) - ring_hw
                if abs(_angdiff(theta, math.pi / 2.0)) < gap_in:
                    d = 1.0
                over(grad, _coverage(d, aa))
            # iris, pupil, glint
            over(grad, _coverage(r - r_iris, aa))
            over(DARK, _coverage(r - r_pupil, aa))
            dg = math.hypot(x - glint_c[0], y - glint_c[1])
            over(GLINT, _coverage(dg - r_glint, aa))

            o = px * 4
            row[o] = int(round(cr))
            row[o + 1] = int(round(cg))
            row[o + 2] = int(round(cb))
            row[o + 3] = int(round(ca * 255.0))
        rows.append(row)
    return rows


def downsample(rows, target):
    """Area-average the master down to target x target RGBA rows."""
    n = MASTER
    scale = n / float(target)
    out = []
    for ty in range(target):
        y0 = ty * scale
        y1 = y0 + scale
        row = bytearray(target * 4)
        for tx in range(target):
            x0 = tx * scale
            x1 = x0 + scale
            acc = [0.0, 0.0, 0.0, 0.0]
            total = 0.0
            sy = int(y0)
            while sy < y1 and sy < n:
                wy = min(y1, sy + 1.0) - max(y0, float(sy))
                if wy <= 0:
                    sy += 1
                    continue
                src = rows[sy]
                sx = int(x0)
                while sx < x1 and sx < n:
                    wx = min(x1, sx + 1.0) - max(x0, float(sx))
                    if wx > 0:
                        wgt = wx * wy
                        o = sx * 4
                        acc[0] += src[o] * wgt
                        acc[1] += src[o + 1] * wgt
                        acc[2] += src[o + 2] * wgt
                        acc[3] += src[o + 3] * wgt
                        total += wgt
                    sx += 1
                sy += 1
            o = tx * 4
            for i in range(4):
                row[o + i] = int(round(acc[i] / total)) if total else 0
        out.append(row)
    return out


def png_bytes(rows, size):
    raw = b"".join(b"\x00" + bytes(r) for r in rows)

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


def ico_bytes(pngs):
    """pngs: {size: png bytes} -> PNG-embedded .ico."""
    sizes = sorted(pngs)
    head = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries = b""
    for s in sizes:
        data = pngs[s]
        entries += struct.pack(
            "<BBBBHHII", 0 if s >= 256 else s, 0 if s >= 256 else s,
            0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return head + entries + b"".join(pngs[s] for s in sizes)


def main():
    master = render(MASTER)
    png256 = png_bytes(downsample(master, 256), 256)
    with open(os.path.join(HERE, "logo.png"), "wb") as fh:
        fh.write(png256)
    pngs = {s: png_bytes(downsample(master, s), s)
            for s in (16, 32, 48, 256)}
    pngs[256] = png256
    with open(os.path.join(HERE, "witness.ico"), "wb") as fh:
        fh.write(ico_bytes(pngs))
    print("wrote logo.png (%d B) and witness.ico (%d B)"
          % (len(png256), os.path.getsize(os.path.join(HERE, "witness.ico"))))


if __name__ == "__main__":
    main()
