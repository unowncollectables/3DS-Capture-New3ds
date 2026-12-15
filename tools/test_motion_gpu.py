"""Exercise the real OpenGL motion path and Tk presentation loop on a PC."""
import random
import statistics
import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "witness"))
from PIL import Image, ImageDraw
import wplayer


def frame(x, w=400):
    image = Image.new("RGB", (w, 240))
    ImageDraw.Draw(image).rectangle((x, 90, x+23, 113), "white")
    return image.tobytes()


def check_pan(player, shift):
    # A scrolling tile field with a stationary, single-pixel HUD and a
    # disoccluded strip. Count large pixel errors against a real midpoint.
    rng = random.Random(31)
    scene = Image.new("RGB", (420, 240))
    pen = ImageDraw.Draw(scene)
    for y in range(0,240,8):
        for x in range(0,420,8):
            pen.rectangle((x,y,x+7,y+7), tuple(rng.randrange(32,220) for _ in range(3)))

    def view(offset):
        pic = scene.crop((offset,0,offset+400,240))
        pen = ImageDraw.Draw(pic)
        pen.rectangle((168,90,232,144), (30,30,30))
        pen.text((174,100),"SCORE 42", fill="white")
        return pic.tobytes()

    pair = [player.ctx.texture((400,240), 3, view(x)) for x in ((shift,0) if shift>0 else (0,-shift))]
    for tex in pair:
        tex.repeat_x = tex.repeat_y = False
    player.motion.invalidate(0)
    mid = player.motion.image(0, pair, .5)
    data = Image.frombytes("RGBA", mid.size, mid.read()).convert("RGB").tobytes()
    ref = view(abs(shift)//2)
    errors = [i//3 for i in range(0,len(ref),3)
              if max(abs(data[i+j]-ref[i+j]) for j in range(3)) > 20]
    hud = sum(168<=p%400<=232 and 90<=p//400<=144 for p in errors)
    print("Pan", shift, "errors",len(errors),"HUD",hud)
    assert hud == 0 and len(errors) < 1800
    # A hard cut must not invent intermediate colours or pull fragments
    # of the previous scene over the new one.
    pair[0].write(bytes([255])*len(ref))
    player.motion.invalidate(0)
    cut = player.motion.image(0, pair, .6)
    assert cut.read() == bytes([255])*(400*240*4)
    print("PASS stationary HUD, camera pan and scene cut")
    for tex in pair:
        tex.release()
    player.motion.invalidate(0)


def main():
    root = tk.Tk()
    root.withdraw()
    errors = []
    with tempfile.TemporaryDirectory() as folder:
        ctl = SimpleNamespace(latest={}, ensure_folder=lambda: folder,
                              fresh=set(), core=SimpleNamespace())
        tab = SimpleNamespace(root=root, ctl=ctl, _fail=errors.append, _say=print)
        player = wplayer.Player(tab)
        print(player.ctx.info["GL_RENDERER"])
        for i, width in enumerate((400, 320)):
            ctl.latest[i] = (0, width, 240, frame(100, width))
            player.upload(1.)
            ctl.latest[i] = (1, width, 240, frame(112, width))
            player.upload(1.05)
            pair = player.tex[i]
            for step in range(5):
                tex = player.motion.image(i, pair, step/4)
                mode = "RGBA" if tex.components == 4 else "RGB"
                result = Image.frombytes(mode, tex.size, tex.read()).convert("RGB")
                assert result.tobytes() == frame(100+step*3, width), (i, step)
        print("PASS two screens, solid moving target, exact quarter positions")
        # Two simultaneous changes: the top should be halfway through
        # its motion, the bottom must already show the new menu in full.
        target = player.ctx.simple_framebuffer((1440, 480), components=3)
        player.duration[1] = .2
        player.draw(target, 1.075)
        result = Image.frombytes("RGB", target.size, target.read(components=3))
        result = result.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        top = result.crop((0, 0, 800, 480))
        bottom = result.crop((800, 0, 1440, 480))
        assert top.getpixel((220, 200))[0] > 230
        assert top.getpixel((202, 200))[0] < 20
        assert bottom.getbbox() == (224, 180, 272, 228), bottom.getbbox()
        player.draw(target, 1.15)
        assert target.read(viewport=(800, 0, 640, 480), components=3) == (
            bottom.transpose(Image.Transpose.FLIP_TOP_BOTTOM).tobytes())
        print("PASS bottom screen shows newest pixels immediately while top interpolates")
        player.handle(wplayer.gl.KEY_F6)
        assert player.source_view
        player.draw(target, 1.075, source=player.source_view)
        raw = Image.frombytes("RGB", target.size, target.read(components=3))
        raw = raw.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        for sid, (x, w) in enumerate(((0,400),(800,320))):
            actual = raw.crop((x,0,x+2*w,480))
            expected = Image.frombytes("RGB",(w,240),ctl.latest[sid][3])
            assert actual.tobytes() == expected.resize(actual.size,Image.Resampling.NEAREST).tobytes()
        player.draw(target, 1.075)
        assert target.read(components=3) == result.transpose(Image.Transpose.FLIP_TOP_BOTTOM).tobytes()
        player.handle(wplayer.gl.KEY_F6)
        assert not player.source_view
        print("PASS F6 shows received frames and preserves recording output")
        player.handle(wplayer.gl.KEY_F6)
        player.handle(wplayer.gl.KEY_F7)
        assert not player.source_view and not player.cfg["interpolate"]
        assert player.cfg["filter"] == "Restore"
        player.draw(target, 1.075)
        clean = Image.frombytes("RGB", target.size, target.read(components=3))
        clean = clean.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        assert clean.getpixel((220,200))[0] < 20
        assert clean.getpixel((266,200))[0] > 230
        assert not player.cleaner["stable"].value
        player.handle(wplayer.gl.KEY_I)
        player.draw(target, 1.075)
        assert target.read(components=3) == result.transpose(Image.Transpose.FLIP_TOP_BOTTOM).tobytes()
        print("PASS F7 shows cleaned current frame only and I restores Motion 60")
        player.handle(wplayer.gl.KEY_T)
        assert player.cfg["bottom"] == "Live"
        player.handle(wplayer.gl.KEY_T)
        assert player.cfg["bottom"] == "Motion"
        player.handle(wplayer.gl.KEY_T)
        assert player.cfg["bottom"] == "Text"
        player.layout(1)
        player.arrival = {0: 4.0, 1: 1.0}
        assert player.active_feed(4.1) == "Bottom feed paused"
        assert player.view_boxes(1100,1080) == {0: (0,210,1100,660)}
        player.arrival[1] = 4.1
        assert player.active_feed(4.1) == ""
        assert len(player.view_boxes(1100,1080)) == 2
        player.draw(target, 4.15)
        stacked = Image.frombytes("RGB", target.size, target.read(components=3))
        assert stacked.crop((0,0,1440,240)).getbbox()
        assert stacked.crop((0,240,1440,480)).getbbox()
        for name in ("Crisp","Smooth","Pixel","Restore"):
            player.handle(wplayer.gl.KEY_P)
            assert player.cfg["filter"] == name
            player.draw(target, 4.15)
        print("PASS missing feed auto-fit, stacked recovery, all filters")
        player.layout(0)
        # Flat noisy patch with a moving, single-pixel vertical stroke.
        rng = random.Random(7)
        for index, x in enumerate((80, 90)):
            noise = bytes(rng.randint(116, 140) for _ in range(400*240))
            sample = Image.frombytes("L", (400, 240), noise).convert("RGB")
            ImageDraw.Draw(sample).line((x, 0, x, 239), fill="black")
            ctl.latest[0] = (index, 400, 240, sample.tobytes())
            player.upload(5.+index*.05)
            cleaned = player.restored(0)[0]
            picture = Image.frombytes("RGBA", cleaned.size, cleaned.read()).convert("L")
            sigma = statistics.pstdev(picture.crop((100,0,400,240)).tobytes())
            baseline = statistics.pstdev(noise)
            assert sigma < baseline*.65, sigma
            assert picture.crop((x,0,x+1,240)).getextrema() == (0,0)
            if index:
                assert picture.crop((80,0,81,240)).getextrema()[0] >= 116
            print("PASS Restore noise deviation %.2f -> %.2f, intact stroke" % (baseline,sigma))
        for shift in (14, -14, 18, -18):
            check_pan(player, shift)
        # At 3.55x zoom, sharpen a mid-contrast vertical edge without
        # overshooting either side. No motion history on the first frame.
        player.layout(2)
        edge = Image.new("RGB", (400,240), (60,)*3)
        ImageDraw.Draw(edge).rectangle((200,0,399,239), (180,)*3)
        ctl.latest[0] = (5,400,240,edge.tobytes())
        player.upload(5.5)
        zoom = player.ctx.simple_framebuffer((1420,852), components=3)
        def edge_contrast():
            player.draw(zoom,5.5)
            row = zoom.read(viewport=(705,400,10,1),components=3)[::3]
            assert min(row)>=60 and max(row)<=180 and list(row)==sorted(row)
            return row[5]-row[4]
        original = edge_contrast()
        player.handle(wplayer.gl.KEY_F7)
        assert edge_contrast() > original+20
        print("PASS F7 fractional scaling tightens edges without overshoot")
        player.handle(wplayer.gl.KEY_I)
        player.layout(0)
        zoom.release()
        # A late delivery and immediate reversal with the same recycled
        # textures. The sender clock rolls over during the turn.
        ctl.capture_ticks = {}
        for n, (x, arrival) in enumerate(((100,6.), (112,6.05), (100,6.11), (112,6.15))):
            ctl.capture_ticks[0] = (0xffffffe0+n*50) & 0xffffffff
            ctl.latest[0] = (10+n,400,240,frame(x))
            player.upload(arrival)
            if n:
                assert player.duration[0] == .05
                assert abs(player.phase_start[0] - (6.+n*.05)) < .00001
                tex = player.motion.image(0,player.tex[0],.25)
                rgb = Image.frombytes("RGBA",tex.size,tex.read()).convert("RGB")
                assert rgb.tobytes() == frame(103 if n%2 else 109)
        ctl.latest[0] = (15,400,240,frame(96))
        ctl.capture_ticks[0] = 218
        player.upload(6.25)
        assert player.duration[0] == 0
        ctl.capture_ticks.clear()
        print("PASS rapid reversals, late frame, timestamp rollover and missing frame")
        target.release()
        swaps = []
        swap = wplayer.gl.swap_buffers

        def measure(window):
            swap(window)
            swaps.append(time.monotonic())

        wplayer.gl.swap_buffers = measure
        start = time.monotonic()
        sequence = [-1, -1]

        def feed():
            seconds = time.monotonic() - start
            for sid, fps in enumerate((20, 5)):
                index = int(seconds * fps)
                if sequence[sid] != index:
                    sequence[sid] = index
                    width = (400, 320)[sid]
                    ctl.latest[sid] = (index, width, 240, frame(50+index*3, width))
            root.after(3, feed)

        feed()
        root.after(4000, root.quit)
        root.mainloop()
        wplayer.gl.swap_buffers = swap
        if not errors:
            player.close()
        root.destroy()
        assert not errors, errors
        steady = [v for v in swaps if v > start+.5]
        rate = (len(steady)-1)/(steady[-1]-steady[0])
        print("20/5 input. Measured %.2f swaps/sec, longest interval %.1f ms" %
              (rate, 1000*max(b-a for a,b in zip(steady, steady[1:]))))
        assert rate > 54


if __name__ == "__main__":
    main()
