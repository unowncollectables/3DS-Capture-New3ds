#!/usr/bin/env python3
"""gen_assets.py -- draws the launcher CIA's HOME Menu banner (256x128
PNG) and its banner sound (short two-note chime, WAV) from scratch.
Original art only: plain shapes and text, no Nintendo assets. Output
goes next to this file (banner.png, banner.wav); both are committed so
the CIA build does not need Pillow."""
import math
import os
import struct
import wave

HERE = os.path.dirname(os.path.abspath(__file__))


def banner():
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGBA", (256, 128), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((8, 16, 248, 112), radius=14, fill=(24, 32, 48, 255),
                        outline=(90, 200, 255, 255), width=4)
    # a little "screen + arrow" mark on the left
    d.rectangle((24, 36, 70, 66), outline=(255, 255, 255, 255), width=3)
    d.rectangle((30, 74, 64, 92), outline=(255, 255, 255, 255), width=3)
    d.polygon([(76, 58), (92, 64), (76, 70)], fill=(90, 200, 255, 255))
    try:
        big = ImageFont.truetype("DejaVuSans-Bold.ttf", 26)
        small = ImageFont.truetype("DejaVuSans.ttf", 14)
    except OSError:
        big = small = ImageFont.load_default()
    d.text((102, 38), "3DS", font=big, fill=(255, 255, 255, 255))
    d.text((102, 64), "CAPTURE", font=big, fill=(90, 200, 255, 255))
    d.text((104, 94), "start / stop", font=small, fill=(200, 200, 200, 255))
    img.save(os.path.join(HERE, "banner.png"))


def chime():
    rate, out = 22050, []
    for f, start, dur in ((880.0, 0.0, 0.35), (1318.5, 0.25, 0.6)):
        for i in range(int(dur * rate)):
            t = i / rate
            out.append((int((start + t) * rate), math.sin(2 * math.pi * f * t) * math.exp(-5 * t)))
    n = int(0.9 * rate)
    buf = [0.0] * n
    for idx, v in out:
        if idx < n:
            buf[idx] += v * 0.35
    with wave.open(os.path.join(HERE, "banner.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, s)) * 32767)) for s in buf))


if __name__ == "__main__":
    banner()
    chime()
    print("wrote banner.png, banner.wav")
