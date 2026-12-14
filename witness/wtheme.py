"""THE WITNESS -- design system (palettes, type, spacing, ttk theme).

WHY THIS MODULE EXISTS

The polish pass ("make it seem like a big company built it") needs
one place where every colour, font size and spacing value is
decided, instead of wui.py's hand-rolled constants copied widget by
widget. Integration code reads the tokens here and never hard-codes
a hex value again, which is also what makes live theme switching
possible: swap the palette dict, re-run apply_theme(), repaint.

Two palettes, one language. DARK evolves the original Witness
theme (near-black surfaces, warm ink, programme gold) rather than
replacing it -- Nate already reads that UI at a glance, and a
redesign that makes him relearn it would be a regression wearing
nicer clothes. LIGHT is the same language on warm paper: same gold
family, same state colours, dark ink. It exists for bright rooms,
where a near-black window is the thing that is hard to read.

STATE COLOUR IS NEVER THE ONLY SIGNAL

Every live state carries a glyph as well as a colour, and the state
WORD is always printed beside it (integration composes
"glyph + word"). Colour-blindness, a washed-out monitor, or
sunlight on the screen can take the colour away; the shape and the
word stay. The glyphs are plain geometric characters chosen for
one reason: they exist in the ordinary Windows fonts (Segoe UI /
the Tk default fallbacks). Fancier symbols (a half-filled circle,
say) render as tofu boxes on some Windows installs, and a tofu box
says nothing at all. The set:

    WORKING       U+25CF BLACK CIRCLE         solid: the engine
                                              is moving
    LOADING       U+25B2 BLACK UP-POINTING    climbing: a load is
                  TRIANGLE                    progressing
    STALE         U+25C6 BLACK DIAMOND        a turned square: same
                                              family, visibly NOT
                                              the healthy circle --
                                              the witness is blind
    CRASHED       U+25A0 BLACK SQUARE         stopped dead: the
                                              stop-button shape
    DISCONNECTED  U+25CB WHITE CIRCLE         hollow: nothing is
                                              arriving any more
    IDLE          U+25A1 WHITE SQUARE         an empty slot: nothing
                                              has started yet

CONTRAST (WCAG relative luminance, see contrast_ratio below)

Normal text must reach 4.5:1; the state words are large bold text
(26 pt), where 3.0:1 is the WCAG floor -- but this app is read
across a room, so the state banners were held to the full 4.5:1
too. Two of the original state colours failed even that aim with
white text, so exactly those two were deepened, and nothing else
was touched:

    WORKING  #2e8b57 -> #247346   white on it: 4.25 -> 5.81
    STALE    #b07d1e -> #94650f   white on it: 3.62 -> 5.09

LOADING (#2e6da4, 5.47), CRASHED (#d42b2b, 5.02) and the greys
(#666666, 5.74) already passed and are unchanged -- deepening a
colour that already passes only costs the calm look for nothing.
The full computed report for both palettes is CONTRAST_REPORT
below (computed at import, so it can never drift from the values
in this file); the verification asserts every pair in it.

One light-theme consequence worth knowing: the programme gold
#FFD02E on warm paper is 1.36:1 -- unreadable. So LIGHT's accent
TOKEN is a deep bronze-gold (#7a5f00, 5.62:1 on the paper) used
for text, borders and indicators, while the bright gold survives
as accent_fill for filled shapes that carry accent_ink text.
Same family, two jobs, each legible in its job.

Headless-safe by construction: importing this module creates no
Tk root and needs no display. Stdlib only, like the rest of the
app.
"""

import ctypes

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:            # a headless import (selftest on a
    tk = None                  # box without Tk) still gets the
    ttk = None                 # tokens and the contrast math

try:
    import wcore
    _STATES = (wcore.WORKING, wcore.LOADING, wcore.STALE,
               wcore.CRASHED, wcore.DISCONNECTED, wcore.IDLE)
except ImportError:            # imported outside the app folder:
    _STATES = ("WORKING", "LOADING", "STALE", "CRASHED",
               "DISCONNECTED", "IDLE")   # wcore's strings, verbatim

WORKING, LOADING, STALE, CRASHED, DISCONNECTED, IDLE = _STATES

# -- state table -----------------------------------------------------
# (background, foreground, glyph) per state. Shared by BOTH
# palettes on purpose: a state's colour is a fact about the game,
# not a decoration of the window around it, so it must not change
# when the window theme does. See the module docstring for why
# WORKING and STALE are deepened from the original wui values and
# why these glyphs were picked.

STATE_TABLE = {
    WORKING: ("#247346", "#ffffff", "●"),
    LOADING: ("#2e6da4", "#ffffff", "▲"),
    STALE: ("#94650f", "#ffffff", "◆"),
    CRASHED: ("#d42b2b", "#ffffff", "■"),
    DISCONNECTED: ("#666666", "#ffffff", "○"),
    IDLE: ("#666666", "#ffffff", "□"),
}


def state_label(state):
    """'● WORKING' -- glyph + word, the only way a state is ever
    shown. Returns the bare word for an unknown state rather than
    raising: a new wcore state must degrade, not crash the wall."""
    entry = STATE_TABLE.get(state)
    if entry is None:
        return str(state)
    return "%s %s" % (entry[2], state)


# -- palettes ----------------------------------------------------------
# Every palette carries the same keys, so integration never has to
# ask which theme is live before reading a token.

DARK = {
    "name": "dark",
    # the original wui constants, unchanged (see wui.py's theme
    # block): near-black surfaces, warm ink, programme gold
    "bg": "#100F12",
    "surface": "#1B1A1F",
    "surface2": "#26252C",
    "ink": "#F5EEE4",
    "dim": "#A89F96",
    "border": "#33322E",
    "accent": "#FFD02E",
    "accent_fill": "#FFD02E",
    "accent_ink": "#100F12",       # near-black on the bright gold:
                                   # 13.02:1 -- white on that gold
                                   # would be illegible, so a filled
                                   # accent surface never takes it
    "feed_bg": "#0A0A0C",
    "feed_fg": "#E8E2D8",
    "sel_bg": "#3A3320",           # dark gold tint, for selections
    "sel_fg": "#F5EEE4",
    "good": "#3FA46A",
    "warn": "#D9A441",
    "bad": "#FF6B5E",
    "info": "#6FA8D8",
    "states": STATE_TABLE,
}

LIGHT = {
    "name": "light",
    # warm paper, same gold family, dark ink. The accent token is
    # the deep bronze-gold explained in the docstring; accent_fill
    # keeps the bright programme gold for filled shapes.
    "bg": "#FAF6EE",
    "surface": "#FFFDF8",
    "surface2": "#EFE9DC",
    "ink": "#1E1B16",
    "dim": "#5F594F",
    "border": "#D8D0BE",
    "accent": "#7A5F00",
    "accent_fill": "#FFD02E",
    "accent_ink": "#1E1B16",       # dark ink on the bright gold,
                                   # as in DARK: white on that gold
                                   # is 1.36:1 in either theme
    "feed_bg": "#F3EEE2",
    "feed_fg": "#22201B",
    "sel_bg": "#F5E6B8",           # pale gold tint, for selections
    "sel_fg": "#1E1B16",
    "good": "#1E6B41",
    "warn": "#94650F",
    "bad": "#B02318",
    "info": "#245A87",
    "states": STATE_TABLE,
}

PALETTES = {"dark": DARK, "light": LIGHT}
DEFAULT_PALETTE = DARK


def get_palette(palette):
    """Accept a palette dict, a palette name ('dark' / 'light'),
    or None (the default dark) and return the dict. Integration
    passes whatever the settings hold without branching."""
    if palette is None:
        return DEFAULT_PALETTE
    if isinstance(palette, str):
        return PALETTES.get(palette.lower(), DEFAULT_PALETTE)
    return palette


# -- typography --------------------------------------------------------
# Segoe UI first: it is the Windows UI font, it is on every machine
# this app runs on, and its figures and capitals stay legible at
# banner size across a room. TkDefaultFont is the fallback token --
# where Segoe UI is absent Tk substitutes its own default rather
# than failing. apply_theme() resolves the preference list against
# the fonts the running Tk actually has (see _resolve_family).

FONT_FAMILY_PREFERENCE = ("Segoe UI", "TkDefaultFont")
MONO_FAMILY_PREFERENCE = ("Consolas", "TkFixedFont")

# The scale, at text_scale 1.0. `small` is the floor of the system:
# 9 pt is the smallest size used anywhere, because anything under
# it is fine print for a reader the app was not built for. The
# state word is banner type -- it is the across-the-room surface.
_BASE_SIZES = {
    "small": 9,
    "base": 10,
    "plain_sentence": 13,
    "brand": 13,
    "title": 17,
    "state_word": 26,
    "mono": 9,
}

TEXT_SCALES = (1.0, 1.2, 1.4)


def _scaled_size(points, text_scale):
    # round to whole points (Tk fonts are integer-sized) and hold
    # the 9 pt floor at every scale, so a small scale factor can
    # never shrink text into fine print
    return max(9, int(round(points * float(text_scale))))


def fonts(text_scale=1.0, family=None, mono_family=None):
    """Font tuples for every role, at the given text scale.

    Returns a dict of Tk font tuples keyed by role, each in plain
    and (where the role uses it) bold form:

        small, base, plain_sentence, brand, title, state_word,
        mono -- plus *_bold variants and the aliases plain /
        state that integration code tends to reach for.

    `family` / `mono_family` let apply_theme() pass the family it
    resolved against the live Tk; called bare, the first
    preference is used.
    """
    fam = family or FONT_FAMILY_PREFERENCE[0]
    mono = mono_family or MONO_FAMILY_PREFERENCE[0]
    s = {key: _scaled_size(pts, text_scale)
         for key, pts in _BASE_SIZES.items()}
    out = {
        "small": (fam, s["small"]),
        "small_bold": (fam, s["small"], "bold"),
        "base": (fam, s["base"]),
        "base_bold": (fam, s["base"], "bold"),
        "plain_sentence": (fam, s["plain_sentence"]),
        "plain_sentence_bold": (fam, s["plain_sentence"], "bold"),
        "brand": (fam, s["brand"], "bold"),
        "title": (fam, s["title"], "bold"),
        "title_plain": (fam, s["title"]),
        "state_word": (fam, s["state_word"], "bold"),
        "mono": (mono, s["mono"]),
        "mono_bold": (mono, s["mono"], "bold"),
    }
    out["plain"] = out["plain_sentence"]
    out["plain_bold"] = out["plain_sentence_bold"]
    out["state"] = out["state_word"]
    return out


# -- spacing -----------------------------------------------------------
# One rhythm, in pixels: every pad in the app is one of these, so
# panels line up on the same grid instead of each carrying its own
# favourite number. The steps double-ish (2/4/8/12/16/24) -- close
# enough to feel even, far enough apart to mean different things.

PAD_XS = 2
PAD_S = 4
PAD_M = 8
PAD_L = 12
PAD_XL = 16
PAD_XXL = 24

PAD_BUTTON = (PAD_M, PAD_XS + 1)     # ttk button padding (x, y)
PAD_TAB = (PAD_M + 2, PAD_S)         # notebook tab padding
PAD_CARD = PAD_L                     # inside a Card.TFrame
PAD_WINDOW = PAD_M                   # the window's outer margin
ROW_HEIGHT = 23                      # tree rows, as the old theme


# -- contrast (WCAG) ---------------------------------------------------

def _rgb(hex_colour):
    h = str(hex_colour).lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _luminance(hex_colour):
    """WCAG relative luminance of an sRGB hex colour."""
    def linear(channel):
        if channel <= 0.03928:
            return channel / 12.92
        return ((channel + 0.055) / 1.055) ** 2.4
    r, g, b = (linear(c) for c in _rgb(hex_colour))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(hex_a, hex_b):
    """WCAG contrast ratio between two hex colours, 1.0..21.0.
    Symmetric: text-on-ground and ground-on-text are the same
    number, which is why the report names pairs 'x_on_y' purely
    for readability."""
    la, lb = _luminance(hex_a), _luminance(hex_b)
    lighter, darker = max(la, lb), min(la, lb)
    return (lighter + 0.05) / (darker + 0.05)


# The text-critical pairs: every place one palette colour is read
# AS TEXT on another. Large-text pairs (the state words) are listed
# too -- they are held to the same 4.5 bar here, see the docstring.
def _palette_report(palette):
    pairs = {
        "ink_on_bg": (palette["ink"], palette["bg"]),
        "ink_on_surface": (palette["ink"], palette["surface"]),
        "ink_on_surface2": (palette["ink"], palette["surface2"]),
        "dim_on_bg": (palette["dim"], palette["bg"]),
        "dim_on_surface": (palette["dim"], palette["surface"]),
        "feed_fg_on_feed_bg": (palette["feed_fg"],
                               palette["feed_bg"]),
        "accent_on_bg": (palette["accent"], palette["bg"]),
        "accent_ink_on_accent_fill": (palette["accent_ink"],
                                      palette["accent_fill"]),
        "sel_fg_on_sel_bg": (palette["sel_fg"], palette["sel_bg"]),
    }
    for state in _STATES:
        bg, fg, _glyph = palette["states"][state]
        pairs["state_%s_fg_on_bg" % state.lower()] = (fg, bg)
    return {key: round(contrast_ratio(a, b), 2)
            for key, (a, b) in sorted(pairs.items())}


def contrast_report():
    """Recompute the report from the live palette values."""
    return {name: _palette_report(palette)
            for name, palette in PALETTES.items()}


CONTRAST_REPORT = contrast_report()

# WCAG bars, named so the verification (and any future palette
# edit) asserts against the rule, not a magic number.
CONTRAST_MIN_NORMAL = 4.5    # normal text
CONTRAST_MIN_LARGE = 3.0     # large bold text (the state words
                             # clear 4.5 anyway -- see docstring)


# -- DPI -----------------------------------------------------------------

def enable_dpi_awareness(root):
    """Best-effort Windows DPI awareness + Tk scaling.

    Without this, Windows bitmap-scales the window on a high-DPI
    display and every glyph goes soft -- the exact opposite of the
    across-the-room legibility this app exists for. Per-monitor
    awareness (shcore, Windows 8.1+) is tried first, the older
    process-wide call (user32) second; then Tk's scaling is set
    from the display's real pixels-per-inch so a point is a point.

    Everything is swallowed: on a non-Windows box, a headless
    import, or an old Windows, the app must simply run as it did
    before. Returns the scaling factor set, or None.
    """
    try:
        shcore = ctypes.windll.shcore
        # PROCESS_PER_MONITOR_DPI_AWARE = 2. The call fails with
        # E_ACCESSDENIED when awareness was already set (e.g. by a
        # manifest) -- that is success wearing an error's clothes,
        # so the result is deliberately not checked.
        shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    if root is None:
        return None
    try:
        ppi = float(root.winfo_fpixels("1i"))
        if ppi <= 0:
            return None
        scaling = ppi / 72.0
        root.tk.call("tk", "scaling", scaling)
        return scaling
    except Exception:
        return None


# -- the ttk theme -------------------------------------------------------

def _resolve_family(root, preferences):
    """First preference the running Tk actually has. TkDefaultFont
    and TkFixedFont are named fonts, not family names, so they are
    returned as the fallback without a lookup."""
    try:
        from tkinter import font as tkfont
        available = set(tkfont.families(root))
    except Exception:
        return preferences[0]
    for family in preferences:
        if family in available or family.startswith("Tk"):
            return family
    return preferences[-1]


def apply_theme(root, palette, text_scale=1.0):
    """Configure the ttk theme (clam) from a palette. Returns the
    Style. Safe to call repeatedly -- theme switching is just a
    second call with the other palette, and every style below is
    (re)configured wholesale rather than patched, so no value from
    the previous palette can linger.

    clam is the base for the same reason wui used it: it is the
    only stock ttk theme that takes full colour configuration on
    every widget class.
    """
    pal = get_palette(palette)
    f = fonts(text_scale,
              family=_resolve_family(root, FONT_FAMILY_PREFERENCE),
              mono_family=_resolve_family(root,
                                            MONO_FAMILY_PREFERENCE))
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    bg, surface, surface2 = pal["bg"], pal["surface"], pal["surface2"]
    ink, dim, border = pal["ink"], pal["dim"], pal["border"]
    accent = pal["accent"]

    # -- the styles the original wui.apply_theme defined ---------
    style.configure(
        ".", background=bg, foreground=ink,
        fieldbackground=surface2, bordercolor=border,
        lightcolor=surface2, darkcolor=bg, troughcolor=surface,
        focuscolor=accent, font=f["base"])
    style.configure("TFrame", background=bg)
    style.configure("TLabel", background=bg, foreground=ink,
                    font=f["base"])
    style.configure("Dim.TLabel", background=bg, foreground=dim,
                    font=f["base"])
    style.configure("Brand.TLabel", background=bg,
                    foreground=accent, font=f["brand"])
    style.configure("TButton", background=surface2, foreground=ink,
                    borderwidth=1, padding=PAD_BUTTON,
                    font=f["base"])
    style.map("TButton",
              background=[("active", surface), ("pressed", pal["sel_bg"]),
                          ("disabled", surface)],
              foreground=[("disabled", dim)])
    style.configure("TCheckbutton", background=bg, foreground=ink,
                    font=f["base"])
    style.map("TCheckbutton", background=[("active", bg)],
              indicatorcolor=[("selected", accent),
                              ("!selected", surface2)])
    style.configure("TEntry", fieldbackground=surface2,
                    foreground=ink, insertcolor=accent, borderwidth=1,
                    font=f["base"])
    style.configure("TNotebook", background=bg, borderwidth=0)
    style.configure("TNotebook.Tab", background=surface,
                    foreground=dim, padding=PAD_TAB, font=f["base"])
    style.map("TNotebook.Tab",
              background=[("selected", surface2)],
              foreground=[("selected", ink)])
    style.configure("Treeview", background=surface,
                    fieldbackground=surface, foreground=ink,
                    rowheight=max(ROW_HEIGHT,
                                  int(round(ROW_HEIGHT * text_scale))),
                    borderwidth=0, font=f["base"])
    style.configure("Treeview.Heading", background=surface2,
                    foreground=ink, relief="flat", font=f["base_bold"])
    style.map("Treeview",
              background=[("selected", pal["sel_bg"])],
              foreground=[("selected", pal["sel_fg"])])
    style.configure("TScrollbar", background=surface2,
                    troughcolor=bg, borderwidth=0, arrowcolor=dim)
    style.map("TScrollbar", background=[("active", surface)])

    # -- new styles for the polished surfaces ----------------------
    style.configure("Title.TLabel", background=bg, foreground=ink,
                    font=f["title"])
    # the plain-English sentence ("what's happening"): base ink,
    # the plain-sentence size, meant to be set wraplength by the
    # caller -- wraplength is geometry, not theme, so it stays at
    # the call site
    style.configure("Plain.TLabel", background=bg, foreground=ink,
                    font=f["plain_sentence"])
    style.configure("PlainBold.TLabel", background=bg, foreground=ink,
                    font=f["plain_sentence_bold"])
    # state banners: one generic style (resting state) plus one per
    # state, painted from the state table so the banner, the chip
    # and the tray can never disagree about a state's colours
    style.configure("State.TLabel", background=surface2,
                    foreground=ink, font=f["state_word"],
                    anchor="center")
    for state in _STATES:
        sbg, sfg, _glyph = pal["states"][state]
        style.configure("State.%s.TLabel" % state, background=sbg,
                        foreground=sfg, font=f["state_word"],
                        anchor="center")
    # a card: a raised panel on the window ground -- surface fill,
    # one border, callers add PAD_CARD of internal padding
    style.configure("Card.TFrame", background=surface,
                    borderwidth=1, relief="solid",
                    bordercolor=border)
    style.configure("Card.TLabel", background=surface, foreground=ink,
                    font=f["base"])
    style.configure("CardDim.TLabel", background=surface,
                    foreground=dim, font=f["base"])
    # the one loud button: filled with the bright gold in both
    # themes (accent_fill), carrying accent_ink text -- the pair
    # the contrast report checks as accent_ink_on_accent_fill
    style.configure("Accent.TButton", background=pal["accent_fill"],
                    foreground=pal["accent_ink"], borderwidth=1,
                    padding=PAD_BUTTON, font=f["base_bold"])
    style.map("Accent.TButton",
              # active/pressed keep the fill (and therefore the
              # checked accent_ink pairing) -- swapping in the
              # text-accent colour on hover would break that
              # pairing in the light theme, where the two golds
              # are different colours
              background=[("active", pal["accent_fill"]),
                          ("pressed", pal["accent_fill"]),
                          ("disabled", surface2)],
              foreground=[("disabled", dim)])
    style.configure("TLabelframe", background=bg, foreground=ink,
                    borderwidth=1, relief="solid", bordercolor=border)
    style.configure("TLabelframe.Label", background=bg,
                    foreground=dim, font=f["base_bold"])
    style.configure("TRadiobutton", background=bg, foreground=ink,
                    font=f["base"])
    style.map("TRadiobutton", background=[("active", bg)],
              indicatorcolor=[("selected", accent),
                              ("!selected", surface2)])
    style.configure("TSpinbox", fieldbackground=surface2,
                    foreground=ink, insertcolor=accent, borderwidth=1,
                    font=f["base"], arrowcolor=dim)
    style.configure("TSeparator", background=border)
    style.configure("Horizontal.TProgressbar",
                    troughcolor=surface, background=accent,
                    bordercolor=border, lightcolor=accent,
                    darkcolor=accent, borderwidth=0, thickness=12)
    style.configure("Vertical.TProgressbar",
                    troughcolor=surface, background=accent,
                    bordercolor=border, lightcolor=accent,
                    darkcolor=accent, borderwidth=0, thickness=12)

    try:
        root.configure(background=bg)
    except Exception:
        pass
    return style
