"""GPU game viewer. GLFW and Tk share the main thread. Only MP4 encoding runs off-thread."""
import json
import math
import queue
import subprocess
from functools import lru_cache
import threading
import time
from pathlib import Path
from tkinter import ttk, Toplevel, StringVar

import glfw as gl
import moderngl as gpu
from PIL import Image, ImageDraw, ImageFont
import imageio_ffmpeg
from wmotion import Motion

LAYOUTS = ("Side by side", "Stacked", "Top only", "Bottom only", "Inset")
RATIOS = (5 / 3, 4 / 3)
FILTERS = ("Restore", "Crisp", "Smooth", "Pixel")
BOTTOM_MODES = ("Text", "Live", "Motion")
DEFAULT = dict(layout=0, brightness=0, contrast=100, saturation=100, sharpness=25,
               bottom="Text", interpolate=True, filter="Restore", positions=[None, None], sizes=[1., 1.])

VERT = """
#version 330
out vec2 uv;
void main(){
    vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
    gl_Position = vec4(p*2.-1.,0.,1.);
    uv = vec2(p.x,1.-p.y);
}
"""
# Run at source resolution once per received frame, before motion estimation.
RESTORE = """
#version 330
uniform sampler2D source, history;
uniform bool stable;
out vec4 color;
const vec3 L = vec3(.299,.587,.114);
void main(){
    ivec2 p=ivec2(gl_FragCoord.xy);
    ivec2 limit=textureSize(source,0)-1;
    vec3 c=texelFetch(source,p,0).rgb;
    vec3 sum=vec3(0.);
    float weight=0.;
    for(int y=-2;y<=2;y++) for(int x=-2;x<=2;x++){
        ivec2 q=clamp(p+ivec2(x,y),ivec2(0),limit);
        vec3 delta=texelFetch(source,q,0).rgb-c;
        float dy=dot(delta,L);
        vec3 chroma=delta-vec3(dy);
        // Allow more variation in colour than in brightness. Reject
        // dissimilar neighbours across sprite outlines and letter strokes.
        float k=exp2(-.42*float(x*x+y*y)-245.*dy*dy-34.*dot(chroma,chroma));
        sum+=k*delta;
        weight+=k;
    }
    c+=sum/weight;
    if(stable){
        vec3 diff=texelFetch(history,p,0).rgb-c;
        float change=max(max(abs(diff.r),abs(diff.g)),abs(diff.b));
        c+=.46*diff*(1.-smoothstep(.015,.065,change));
    }
    color=vec4(c,1.);
}
"""

FRAG = """
#version 330
in vec2 uv;
out vec4 color;
uniform sampler2D currentFrame;
uniform vec4 adjust;
uniform bool overlay;
uniform bool textMode, crisp, restore, realFrames;
vec3 nearColor(vec3 delta){
    // Average similar colours without pulling high contrast outlines
    // into their neighbours. Threshold is in normalized RGB space.
    return delta * (1.-smoothstep(.035,.155,length(delta)));
}
vec3 sampleAt(vec2 p){
    return texture(currentFrame,p).rgb;
}
void main(){
    if(overlay){color=texture(currentFrame,uv);return;}
    vec2 d=1./vec2(textureSize(currentFrame,0));
    vec2 p=uv;
    if(textMode || crisp || restore){
        // Preserve flat pixel interiors. Limit the transition between
        // adjacent texels to one output pixel at fractional zoom.
        vec2 s=uv/d;
        vec2 footprint=clamp(fwidth(s),vec2(.001),vec2(1.));
        vec2 offset=fract(s)-.5;
        vec2 inner=.5*(1.-footprint);
        vec2 snapped=(floor(s)+.5+(offset-clamp(offset,-inner,inner))/footprint)*d;
        // Real frames have no subpixel motion warp to smooth over. Give
        // them a tighter transition while keeping fractional zoom antialiased.
        float focus=realFrames ? .32+.56*smoothstep(0.,.46,adjust.w) : .32;
        p=mix(uv,snapped,textMode ? 1. : (restore ? focus : .78));
    }
    vec3 c=sampleAt(p);
    vec3 e=sampleAt(p+vec2(d.x,0)), w=sampleAt(p-vec2(d.x,0));
    vec3 n=sampleAt(p+vec2(0,d.y)), s=sampleAt(p-vec2(0,d.y));
    vec3 avg=(e+w+n+s)*.25;
    vec3 edge=c-avg;
    float detail=smoothstep(.015,.08,length(edge));
    if(textMode && !restore){
        // Sharpen luminance only so JPEG colour bleed stays subdued.
        float luma=dot(edge,vec3(.299,.587,.114));
        float gain=smoothstep(.025,.12,abs(luma))*adjust.w;
        c+=vec3(clamp(luma*gain,-.05,.05));
    }else if(crisp || restore){
        if(crisp) c+=.16*(nearColor(e-c)+nearColor(w-c)+nearColor(n-c)+nearColor(s-c));
        // Bound sharpening by the original local luminance range.
        vec3 l=vec3(.299,.587,.114);
        float y=dot(c,l);
        float lo=min(min(dot(e,l),dot(w,l)),min(dot(n,l),dot(s,l)));
        float hi=max(max(dot(e,l),dot(w,l)),max(dot(n,l),dot(s,l)));
        float limit=restore ? .035 : .055;
        float gain=restore ? 1. : 1.8;
        if(realFrames && !textMode){
            // Emphasize mid-contrast detail, leave flat areas and hard
            // outlines alone. Keep colour noise out of the sharpening pass.
            gain+=1.05*(1.-smoothstep(.32,.70,hi-lo));
            limit=.05;
        }
        float boost=dot(c-avg,l)*adjust.w*gain*smoothstep(.07,.22,hi-lo);
        c+=vec3(clamp(boost,max(-limit,min(lo-y,0.)),min(limit,max(hi-y,0.))));
    }else{
        c+=clamp(edge,vec3(-.10),vec3(.10))*mix(-.35,adjust.w,detail);
    }
    c=mix(vec3(dot(c,vec3(.299,.587,.114))),c,adjust.z);
    color=vec4((c-.5)*adjust.y+.5+adjust.x,1.);
}
"""


def clamp(x, a, b):
    return min(b, max(a, x))


def rectangles(w, h, cfg):
    """Aspect-preserving boxes in top-left coordinates, in paint order."""
    mode = cfg["layout"]
    boxes = {}
    for i, ratio in enumerate(RATIOS):
        if mode in (2, 3) and mode != i + 2:
            continue
        x = y = .5
        height = min(h, w / ratio)
        if mode == 0:
            height = min(h, w / 3)
            x += (-RATIOS[1] if i == 0 else RATIOS[0]) * height / (2*w)
        elif mode == 1:
            height = min(h / 2, w / RATIOS[0])
            y += (i - .5) * height / h
        elif mode == 4 and i:
            height *= .34
            x, y = .98 - height*ratio/(2*w), .98 - height/(2*h)
        if cfg["positions"][i]:
            x, y = cfg["positions"][i]
        bh = max(1, round(min(height * cfg["sizes"][i], h, w/ratio)))
        bw = min(w, round(bh * ratio))
        boxes[i] = (clamp(round(x*w-bw/2), 0, w-bw),
                    clamp(round(y*h-bh/2), 0, h-bh), bw, bh)
    return boxes


# Integer scaling in LAYOUTS order. Lock the canvas for the whole clip.
RECORD_SIZES = ((2160, 720), (1200, 1440), (1600, 960), (1280, 960), (1600, 960))


@lru_cache(maxsize=1)
def recording_encoder():
    # A bundled encoder can still be unavailable on the installed driver.
    try:
        subprocess.run([
            imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-f", "lavfi",
            "-i", "color=size=2160x720:rate=60", "-frames:v", "1",
            "-c:v", "h264_nvenc", "-preset", "p4", "-f", "null", "-"
        ], check=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "h264_nvenc"
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return "libx264"


class Recorder(threading.Thread):
    """Constant frame timestamps even if the renderer skips a refresh."""
    def __init__(self, folder, size, fps=30):
        super().__init__()
        self.path = Path(folder) / ("Witness-%s.mp4" % time.time_ns())
        self.size = size
        self.fps = fps
        self.frames = queue.Queue(4)
        self.start_time = None
        self.last = -1
        self.error = None
        self.start()

    def due(self, stamp):
        if self.start_time is None:
            self.start_time = stamp
        index = round((stamp - self.start_time) * self.fps)
        if index > self.last and not self.frames.full():
            return index

    def offer(self, index, target):
        self.frames.put_nowait((index, target.read(components=3)))
        self.last = index

    def run(self):
        try:
            self.encoder = recording_encoder()
            params = (["-preset", "p4", "-rc", "vbr", "-cq", "16", "-b:v", "0"]
                      if self.encoder == "h264_nvenc" else ["-preset", "veryfast", "-crf", "16"])
            writer = imageio_ffmpeg.write_frames(
                str(self.path), self.size, fps=self.fps, codec=self.encoder, quality=None,
                output_params=["-vf", "vflip", *params, "-movflags", "+faststart"])
            writer.send(None)
            try:
                prev, last = None, -1
                for index, data in iter(self.frames.get, None):
                    for _ in range(index - last - 1):
                        writer.send(prev or data)
                    writer.send(data)
                    prev, last = data, index
            finally:
                writer.close()
            if last < 0 or not self.path.exists() or self.path.stat().st_size < 512:
                raise RuntimeError("No video frames were saved")
        except Exception as exc:
            self.error = str(exc)

    def finish(self):
        while self.is_alive():
            try:
                self.frames.put(None, timeout=.1)
                break
            except queue.Full:
                continue
        self.join()


class Player:
    def __init__(self, tab):
        self.tab = tab
        self.root = tab.root
        self.cfg = dict(DEFAULT)
        self.preset_path = Path(tab.ctl.ensure_folder()) / "game-presets.json"
        self.panel = self.rec = self.drag = self.full = None
        self.name = "Default"
        self.presets = {}
        if self.preset_path.exists():
            self.presets = json.loads(self.preset_path.read_text(encoding="utf8"))
            self.load("Default")
        if not gl.init():
            raise RuntimeError("GLFW could not start")
        gl.window_hint(gl.CONTEXT_VERSION_MAJOR, 3)
        gl.window_hint(gl.CONTEXT_VERSION_MINOR, 3)
        gl.window_hint(gl.OPENGL_PROFILE, gl.OPENGL_CORE_PROFILE)
        self.win = gl.create_window(1100, 620, "The Witness   |   Game Mode", None, None)
        if not self.win:
            gl.terminate()
            raise RuntimeError("OpenGL 3.3 is required")
        try:
            gl.make_context_current(self.win)
            gl.swap_interval(1)
            gl.set_window_size_limits(self.win, 480, 280, gl.DONT_CARE, gl.DONT_CARE)
            self.ctx = gpu.create_context(require=330)
            self.program = self.ctx.program(vertex_shader=VERT, fragment_shader=FRAG)
            self.motion = Motion(self.ctx, VERT)
            self.cleaner = self.ctx.program(vertex_shader=VERT, fragment_shader=RESTORE)
            self.cleaner["history"] = 1
            self.clean_quad = self.ctx.vertex_array(self.cleaner, [])
            self.cleaned = {}
            self.cleaned_entry = {}
            self.cleaned_motion = {}
            self.next_frame = 0.
            self.quad = self.ctx.vertex_array(self.program, [])
            self.target = None
            threading.Thread(target=recording_encoder, daemon=True).start()
            self.tex = {}
            self.entries = {}
            self.previous_entry = {}
            self.arrival = {}
            self.duration = {}
            self.capture_ticks = {}
            self.phase_start = {}
            self.bar = self.ctx.texture((960, 52), 4)
            self.bar_key = None
            self.status = None
            self.source_view = False
            self.solo = None
            self.badge = self.ctx.texture((280, 36), 4)
            self.bar_box = None
            self.buttons = []
            self.last_move = time.monotonic()
            self.borderless = False
            self.dirty = True
            self.callback = None
            self.last_size = None
            self.cursor = (0, 0)
            self.actions = []
            gl.set_key_callback(self.win, self.key)
            gl.set_cursor_pos_callback(self.win, self.move)
            gl.set_mouse_button_callback(self.win, self.click)
            gl.set_scroll_callback(self.win, self.scroll)
            self.callback = self.root.after(1, self.tick)
        except Exception:
            gl.destroy_window(self.win)
            gl.terminate()
            raise

    def load(self, name):
        data = self.presets.get(name)
        if data:
            self.cfg = {**DEFAULT, **json.loads(json.dumps(data))}
            if "blend" in data and "interpolate" not in data:
                self.cfg["interpolate"] = data["blend"]
            self.cfg.pop("blend", None)
            if self.cfg.pop("pixel", False):
                self.cfg["filter"] = "Pixel"
            self.name = name
            self.dirty = True

    def options(self):
        if self.panel:
            self.panel.lift()
            return
        panel = self.panel = Toplevel(self.root)
        panel.title("Game Mode   |   Picture & presets")
        panel.attributes("-topmost", True)
        body = ttk.Frame(panel, padding=16)
        body.pack(fill="both", expand=True)
        name = StringVar(panel, self.name)
        ttk.Label(body, text="Game preset").pack(anchor="w")
        field = ttk.Combobox(body, textvariable=name, values=sorted(self.presets), width=32)
        field.pack(fill="x", pady=5)

        def done():
            self.panel = None
            panel.destroy()

        def save():
            key = name.get().strip()
            if not key:
                return
            self.presets[key] = json.loads(json.dumps(self.cfg))
            tmp = self.preset_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.presets, indent=2), encoding="utf8")
            tmp.replace(self.preset_path)
            self.name = key
            done()

        def select(event):
            self.load(name.get())
            done()
            self.options()

        field.bind("<<ComboboxSelected>>", select)
        ttk.Label(body, text="Bottom screen (T)").pack(anchor="w", pady=(8, 0))
        self.bottom_choice = ttk.Combobox(body, values=BOTTOM_MODES, state="readonly")
        self.bottom_choice.set(self.cfg["bottom"])
        self.bottom_choice.pack(fill="x", pady=4)
        self.bottom_choice.bind("<<ComboboxSelected>>",
                                lambda event: self.set_bottom(event.widget.get()))
        ttk.Label(body, text="Text keeps menus crisp. Live shows raw timing.\n"
                  "Motion follows the top screen's interpolation.").pack(anchor="w")
        for key, low, high in (("brightness", -35, 35), ("contrast", 50, 160),
                               ("saturation", 0, 180), ("sharpness", 0, 100)):
            label = ttk.Label(body, text=f"{key.title()}   {self.cfg[key]}")
            label.pack(anchor="w", pady=(8, 0))

            def change(value, k=key, widget=label):
                self.cfg[k] = round(float(value))
                widget.configure(text=f"{k.title()}   {self.cfg[k]}")
                self.dirty = True

            ttk.Scale(body, from_=low, to=high, value=self.cfg[key],
                      command=change).pack(fill="x")
        ttk.Label(body, text="Drag to move   /   Wheel to resize\n1-5 layout   /   Space resets placement\nF6 source view   /   F7 Restore with real frames\nP image filter   /   I Motion 60 / Low lag   /   R record\nB borderless   /   F11 fullscreen").pack(pady=12)
        ttk.Button(body, text="Save preset", command=save).pack(fill="x")
        ttk.Button(body, text="Done", command=done).pack(fill="x", pady=4)
        panel.protocol("WM_DELETE_WINDOW", done)


    def layout(self, n):
        self.cfg.update(layout=n, sizes=[1., 1.], positions=[None, None])

    def fullscreen(self):
        if self.full:
            x, y, w, h = self.full
            self.full = None
            gl.set_window_attrib(self.win, gl.DECORATED, not self.borderless)
        else:
            self.full = (*gl.get_window_pos(self.win), *gl.get_window_size(self.win))
            cx, cy, ww, wh = self.full
            def distance(m):
                mx, my = gl.get_monitor_pos(m)
                mw, mh = gl.get_video_mode(m).size
                return math.hypot(cx+ww/2-mx-mw/2, cy+wh/2-my-mh/2)
            monitor = min(gl.get_monitors(), key=distance)
            x, y = gl.get_monitor_pos(monitor)
            w, h = gl.get_video_mode(monitor).size
            gl.set_window_attrib(self.win, gl.DECORATED, False)
        gl.set_window_pos(self.win, x, y)
        gl.set_window_size(self.win, w, h)

    def record(self):
        if self.rec:
            rec, self.rec = self.rec, None
            rec.finish()
            self.ctx.screen.use()
            for attachment in (*self.target.color_attachments, self.target.depth_attachment):
                if attachment is not None:
                    attachment.release()
            self.target.release()
            self.target = None
            self.tab._say(rec.error or f"Saved {rec.path}")
        else:
            size = RECORD_SIZES[self.cfg["layout"]]
            self.target = self.ctx.simple_framebuffer(size, components=3)
            self.rec = Recorder(self.tab.ctl.ensure_folder(), size, 60 if self.cfg["interpolate"] else 30)

    def set_bottom(self, mode):
        self.cfg["bottom"] = mode
        if self.panel:
            self.bottom_choice.set(mode)
        self.dirty = True

    def handle(self, k):
        self.last_move = time.monotonic()
        self.dirty = True
        if k == gl.KEY_ESCAPE:
            if self.full:
                self.fullscreen()
            else:
                gl.set_window_should_close(self.win, True)
        elif k == gl.KEY_F11:
            self.fullscreen()
        elif k == gl.KEY_B and not self.full:
            self.borderless = not self.borderless
            gl.set_window_attrib(self.win, gl.DECORATED, not self.borderless)
        elif k == gl.KEY_R:
            self.record()
        elif k == gl.KEY_C:
            self.options()
        elif k == gl.KEY_F6:
            self.source_view = not self.source_view
        elif k == gl.KEY_F7:
            self.source_view = False
            self.cfg.update(filter="Restore", interpolate=False)
        elif k == gl.KEY_I:
            self.source_view = False
            self.cfg["interpolate"] = not self.cfg["interpolate"]
        elif k == gl.KEY_P:
            self.source_view = False
            self.cfg["filter"] = FILTERS[(FILTERS.index(self.cfg["filter"])+1) % len(FILTERS)]
        elif k == gl.KEY_T:
            index = BOTTOM_MODES.index(self.cfg["bottom"])
            self.set_bottom(BOTTOM_MODES[(index+1) % len(BOTTOM_MODES)])
        elif k == gl.KEY_L:
            self.layout((self.cfg["layout"]+1) % 5)
        elif k == gl.KEY_SPACE:
            self.layout(self.cfg["layout"])
        elif gl.KEY_1 <= k <= gl.KEY_5:
            self.layout(k-gl.KEY_1)

    def key(self, win, key, scan, action, mods):
        if action == gl.PRESS:
            self.actions.append(key)

    def view_boxes(self, width, height):
        if self.solo is not None and self.cfg["layout"] in (0, 1, 4):
            # Temporary fit. Leave the user's two-screen arrangement intact.
            return rectangles(width, height, dict(DEFAULT, layout=2+self.solo))
        return rectangles(width, height, self.cfg)

    def active_feed(self, now):
        fresh = [i for i, t in self.arrival.items() if now-t <= 2.]
        solo = fresh[0] if len(fresh) == 1 else None
        if solo != self.solo:
            self.dirty = True
            self.drag = None
            self.solo = solo
        if not self.entries:
            return "Waiting for a picture"
        if not fresh:
            return "Picture paused - no new frames"
        if solo is not None and self.cfg["layout"] != 2+solo:
            name = "Bottom" if solo == 0 else "Top"
            return name + (" feed paused" if 1-solo in self.entries else " feed not received")
        return ""

    def hit(self):
        if self.solo is not None and self.cfg["layout"] in (0, 1, 4):
            return None
        x, y = self.cursor
        boxes = self.view_boxes(*gl.get_window_size(self.win))
        for i in reversed(boxes):
            a, b, w, h = boxes[i]
            if a <= x < a+w and b <= y < b+h:
                return i, (x-a-w/2, y-b-h/2)
        return None

    def click(self, win, button, action, mods):
        if action != gl.PRESS:
            self.drag = None
        elif button == gl.MOUSE_BUTTON_RIGHT:
            self.actions.append(gl.KEY_C)
        elif button == gl.MOUSE_BUTTON_LEFT:
            if self.bar_box:
                x, y, w, h = self.bar_box
                a, b = self.cursor
                if x <= a < x+w and y <= b < y+h:
                    self.actions.append(self.buttons[int((a-x)*len(self.buttons)/w)])
                    return
            self.drag = self.hit()

    def move(self, win, x, y):
        self.cursor = x, y
        self.last_move = time.monotonic()
        if self.drag:
            i, (dx, dy) = self.drag
            w, h = gl.get_window_size(win)
            if w and h:
                pos = list(self.cfg["positions"])
                pos[i] = [clamp((x-dx)/w, 0, 1), clamp((y-dy)/h, 0, 1)]
                self.cfg["positions"] = pos
                self.dirty = True

    def scroll(self, win, dx, dy):
        hit = self.hit()
        if hit:
            sizes = list(self.cfg["sizes"])
            sizes[hit[0]] = clamp(sizes[hit[0]] * 1.1**dy, .15, 4)
            self.cfg["sizes"] = sizes
            self.dirty = True

    def upload(self, now):
        for i, entry in self.tab.ctl.latest.items():
            if entry is self.entries.get(i):
                continue
            _, w, h, data = entry
            self.motion.invalidate(i)
            if i not in self.tex or self.tex[i][0].size != (w, h):
                for texture in self.tex.get(i, ()):
                    texture.release()
                self.tex[i] = [self.ctx.texture((w, h), 3, data) for _ in range(2)]
                for texture in self.tex[i]:
                    texture.repeat_x = texture.repeat_y = False
            else:
                self.tex[i].reverse()
                self.tex[i][0].write(data)
            elapsed = now - self.arrival.get(i, now)
            prev = self.entries.get(i)
            tick = getattr(self.tab.ctl, "capture_ticks", {}).get(i)
            last_tick = self.capture_ticks.get(i)
            self.capture_ticks[i] = tick
            period = elapsed
            if tick is not None and last_tick is not None and tick != last_tick:
                period = ((tick - last_tick) & 0xffffffff) / 1000.
            # A missing source frame can hide a turn. Never synthesize a
            # path over it or carry old motion across a capture restart.
            consecutive = (prev is not None and prev[1:3] == entry[1:3]
                           and (entry[0] - prev[0]) & 0xffffffff == 1)
            valid = consecutive and 0 < elapsed < .3 and 0 < period < (.15 if i == 0 else .3)
            end = self.phase_start.get(i, now) + self.duration.get(i, 0)
            self.phase_start[i] = now
            if valid and self.duration.get(i):
                # Catch up on late deliveries by at most one display refresh.
                # Never queue an old direction behind the current frame.
                self.phase_start[i] = clamp(end, now - min(period*.5, 1/60), now)
            self.duration[i] = period if valid else 0
            self.arrival[i] = now
            self.previous_entry[i] = self.entries.get(i)
            self.entries[i] = entry
            self.dirty = True

    def restored(self, sid):
        raw = self.tex[sid]
        frames = self.cleaned.get(sid)
        if not frames or frames[0].size != raw[0].size:
            for fb in frames or ():
                fb.color_attachments[0].release()
                fb.release()
            frames = self.cleaned[sid] = [self.motion.allocate(raw[0].size, "f1") for _ in raw]
            self.cleaned_entry.pop(sid, None)
        motion = self.cfg["interpolate"]
        if self.cleaned_motion.get(sid) != motion:
            self.cleaned_motion[sid] = motion
            self.cleaned_entry.pop(sid, None)
            self.motion.invalidate(sid)
        if self.cleaned_entry.get(sid) is not self.entries[sid]:
            # Only reuse history across consecutive arrivals. Rebuild both
            # buffers after switching filters, losing a feed or resizing.
            continuous = (motion and sid in self.cleaned_entry and bool(self.duration[sid])
                          and self.cleaned_entry[sid] is self.previous_entry[sid])
            if continuous:
                frames.reverse()
            elif motion:
                self.cleaner["stable"] = False
                raw[1].use(0)
                raw[1].use(1)
                frames[1].use()
                self.clean_quad.render(vertices=3)
            raw[0].use(0)
            frames[1].color_attachments[0].use(1)
            self.cleaner["stable"] = continuous
            frames[0].use()
            self.clean_quad.render(vertices=3)
            self.cleaned_entry[sid] = self.entries[sid]
        return [fb.color_attachments[0] for fb in frames]

    def draw(self, target, now, source=False):
        target.use()
        target.clear(.018, .022, .03, 1)
        w, h = self.last_size if target is self.ctx.screen else target.size
        c = self.cfg
        self.program["adjust"] = tuple(c[k]/100 for k in
                                         ("brightness", "contrast", "saturation", "sharpness"))
        # The overlay branch copies the sampled RGB without picture adjustments.
        self.program["overlay"] = source
        for i, (x, y, bw, bh) in self.view_boxes(w, h).items():
            if i not in self.tex:
                continue
            f = gpu.NEAREST if source or c["filter"] == "Pixel" else gpu.LINEAR
            self.program["crisp"] = i == 0 and c["filter"] == "Crisp"
            self.program["textMode"] = i == 1 and c["bottom"] == "Text"
            phase = 1.
            restore = not source and c["filter"] == "Restore"
            self.program["restore"] = restore
            self.program["realFrames"] = restore and not c["interpolate"]
            pair = self.restored(i) if restore else self.tex[i]
            texture = pair[0]
            if not source and c["interpolate"] and (i == 0 or c["bottom"] == "Motion") and self.duration[i]:
                phase = clamp((now-self.phase_start[i])/self.duration[i], 0., 1.)
                texture = self.motion.image(i, pair, phase)
            target.use()
            texture.filter = f, f
            texture.use(0)
            self.dirty |= phase < 1.
            self.ctx.viewport = (x, h-y-bh, bw, bh)
            self.quad.render(vertices=3)

    def toolbar(self):
        c = self.cfg
        labels = (LAYOUTS[c["layout"]], "Motion 60" if c["interpolate"] else "Low lag",
                  c["filter"], "Picture", "Reset",
                  "Stop MP4" if self.rec else "Record", "Border", "Exit full" if self.full else "Full")
        if self.source_view:
            labels = (labels[0], "Source", "Unfiltered", *labels[3:])
        self.buttons = [gl.KEY_L, gl.KEY_I, gl.KEY_P, gl.KEY_C, gl.KEY_SPACE,
                        gl.KEY_R, gl.KEY_B, gl.KEY_F11]
        if labels != self.bar_key:
            im = Image.new("RGBA", self.bar.size, "#141822")
            draw = ImageDraw.Draw(im)
            try:
                font = ImageFont.truetype("segoeuib.ttf", 16)
            except OSError:
                font = ImageFont.load_default()
            for n, label in enumerate(labels):
                color = "#ff6969" if n == 5 and self.rec else "#ffcf55" if n < 3 else "#f3f4fa"
                draw.text((60+120*n, 25), label, fill=color, anchor="mm", font=font)
                draw.line((120*n, 12, 120*n, 40), fill="#343947")
            self.bar.write(im.tobytes())
            self.bar_key = labels
        w, h = gl.get_window_size(self.win)
        bw = min(960, w-16)
        bh = max(34, round(bw*52/960))
        x = (w-bw)//2
        self.bar_box = x, h-bh-10, bw, bh
        self.ctx.viewport = (x, 10, bw, bh)
        self.program["overlay"] = True
        self.bar.use(0)
        self.quad.render(vertices=3)

    def draw_status(self, message):
        if message != self.status:
            im = Image.new("RGBA", self.badge.size, "#9a2635" if self.rec else "#252d40")
            draw = ImageDraw.Draw(im)
            try:
                font = ImageFont.truetype("segoeuib.ttf", 15)
            except OSError:
                font = ImageFont.load_default()
            draw.text((140, 18), message, fill="white", anchor="mm", font=font)
            self.badge.write(im.tobytes())
        self.ctx.viewport = (12, self.last_size[1]-48, 280, 36)
        self.program["overlay"] = True
        self.badge.use(0)
        self.quad.render(vertices=3)

    def tick(self):
        self.callback = None
        try:
            gl.poll_events()
            for key in self.actions:
                self.handle(key)
            self.actions.clear()
            if gl.window_should_close(self.win):
                self.close()
                return
            now = time.monotonic()
            # Schedule against absolute deadlines so render cost does not
            # accumulate. Skip missed slots instead of queuing stale frames.
            if self.cfg["interpolate"]:
                if now < self.next_frame:
                    self.schedule()
                    return
                self.next_frame += (1 + int((now-self.next_frame)*60)) / 60
            else:
                self.next_frame = now
            self.upload(now)
            feed = self.active_feed(now)
            size = gl.get_framebuffer_size(self.win)
            show = now-self.last_move < 2.6 or not self.entries
            if self.rec:
                if self.rec.error:
                    self.record()
                else:
                    # Use the scheduled refresh to avoid jitter at frame boundaries.
                    stamp = self.next_frame - 1/60 if self.cfg["interpolate"] else now
                    index = self.rec.due(stamp)
                    if index is not None:
                        self.draw(self.target, now)
                        self.rec.offer(index, self.target)
            message = ("REC - " + feed if feed else "Recording MP4") if self.rec else feed
            if self.source_view:
                message = ("REC  |  " if self.rec else "") + "Source  |  F6 to return" + ("  |  " + feed if feed else "")
            self.dirty |= message != self.status
            if min(size) > 0 and (self.dirty or size != self.last_size or show != bool(self.bar_box)):
                self.dirty = False
                self.last_size = size
                self.ctx.screen.viewport = (0, 0, *size)
                self.draw(self.ctx.screen, now, source=self.source_view)
                if show:
                    self.toolbar()
                else:
                    self.bar_box = None
                if message:
                    self.draw_status(message)
                self.status = message
                gl.swap_buffers(self.win)
            self.schedule()
        except Exception as exc:
            self.close()
            self.tab._fail(f"Game Mode stopped. {exc}")

    def schedule(self):
        delay = 7
        if self.cfg["interpolate"]:
            delay = max(1, int(1000*(self.next_frame-time.monotonic())))
        self.callback = self.root.after(delay, self.tick)

    def close(self):
        if self.callback:
            self.root.after_cancel(self.callback)
        if self.panel:
            self.panel.destroy()
        if self.rec:
            self.record()
        self.tab.player = None
        self.tab.ctl.core.game_mode = False
        self.tab.ctl.fresh.update(self.tab.ctl.latest)
        self.ctx.release()
        gl.destroy_window(self.win)
        gl.terminate()
