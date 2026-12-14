"""THE WITNESS -- friendly dialogs and empty states.

Why this module exists: Nate reads this app, he does not debug
it. A raw traceback on screen tells him nothing except "it
broke", and it gives Ghost nothing to work from either. So
every failure the UI has to surface goes through here and
comes out as two layers:

  * a plain sentence Nate can act on ("Couldn't save that
    packet -- the captures folder may be full"), and
  * the ugly detail (a traceback, a path, an OS error) folded
    away behind a "Show details" toggle, there when he wants
    to copy it into chat for Ghost, invisible when he doesn't.

Same reasoning for the empty states: a blank LIVE tab looks
broken. A screen that says "Waiting for your 3DS..." and what
to do next is the app working exactly as designed.

Integration note: this module only builds helpers. wui.py
decides WHEN to call them; nothing here reaches into the app.

Importing this module must be free: tkinter is imported (that
alone opens no window and needs no display), but no Tk root is
created at import time, so headless checks can import it too.

Stdlib only, like the rest of the app.
"""

import tkinter as tk
from tkinter import messagebox, ttk

__all__ = ["show_error", "show_info", "confirm", "empty_state"]


# -- theme tokens (optional) -----------------------------------------
# The theme lane owns the palette in wtheme, when it exists.
# This lane must not depend on it: if wtheme is missing, half
# built, or shaped differently than expected, we quietly fall
# back to ttk defaults rather than taking the dialogs down
# with it. A dialog that renders plainly beats no dialog.

def _tokens():
    """Best-effort wtheme tokens as a dict; {} when unavailable."""
    try:
        import wtheme
    except Exception:
        return {}
    tokens = {}
    # A TOKENS/COLOURS dict, if the theme lane provides one,
    # wins; loose module constants (the wui.py house pattern:
    # BG / SURFACE / INK / DIM / ACCENT / FEED_BG ...) fill in
    # whatever it doesn't name.
    for attr in ("TOKENS", "COLOURS", "COLORS", "PALETTE"):
        try:
            table = getattr(wtheme, attr, None)
        except Exception:
            table = None
        if isinstance(table, dict):
            tokens.update(table)
    for name in ("BG", "SURFACE", "SURFACE2", "INK", "DIM",
                 "ACCENT", "FEED_BG", "FEED_FG", "BORDER"):
        try:
            value = getattr(wtheme, name, None)
        except Exception:
            value = None
        if isinstance(value, str) and value:
            tokens.setdefault(name, value)
    return tokens


def _style_or(parent, wanted, fallback="TLabel"):
    """`wanted` ttk style if it is actually defined, else fallback.

    ttk is forgiving to a fault here: asking for a style nobody
    defined does not raise, it just renders oddly/invisibly in
    some themes. So we ask the style database first -- a style
    counts as existing only if some property lookup answers.
    Any surprise (no root yet, odd master, Tcl error) degrades
    to the fallback, never to an exception: callers are often
    already handling a failure when they reach for a dialog.
    """
    try:
        style = ttk.Style(parent)
        for prop in ("font", "foreground", "background"):
            try:
                if style.lookup(wanted, prop):
                    return wanted
            except tk.TclError:
                continue
    except Exception:
        pass
    return fallback


def _centre(win, master):
    """Centre `win` on `master`, best-effort.

    "Best-effort" is the operative word: masters in the wild
    are withdrawn, iconified, mid-destroy, or not windows at
    all. Any of that just leaves the window where Tk put it --
    a slightly off-centre dialog is fine, a crashed error
    handler is not.
    """
    try:
        win.update_idletasks()
        width = max(win.winfo_reqwidth(), win.winfo_width(), 1)
        height = max(win.winfo_reqheight(), win.winfo_height(), 1)
        try:
            mx = master.winfo_rootx()
            my = master.winfo_rooty()
            mw = max(master.winfo_width(), 1)
            mh = max(master.winfo_height(), 1)
            x = mx + (mw - width) // 2
            y = my + (mh - height) // 2
        except Exception:
            x = (win.winfo_screenwidth() - width) // 2
            y = (win.winfo_screenheight() - height) // 2
        # Never park a corner off-screen, even if the master is.
        x = max(0, min(x, max(win.winfo_screenwidth() - width, 0)))
        y = max(0, min(y, max(win.winfo_screenheight() - height, 0)))
        win.geometry("+%d+%d" % (x, y))
    except Exception:
        pass


def _refit(win):
    """Grow/shrink a dialog to fit its current contents.

    Used when the details fold-out opens or closes: the window
    follows the content instead of the text area squeezing into
    whatever height the folded dialog happened to have.
    """
    try:
        win.update_idletasks()
        win.geometry("%dx%d" % (max(win.winfo_reqwidth(), 320),
                                max(win.winfo_reqheight(), 120)))
    except Exception:
        pass


# -- the shared dialog shell ------------------------------------------

def _dialog(master, title, message, details=None,
            buttons=(("OK", True),), default_index=0,
            resizable=False):
    """Build and run one modal dialog; return the chosen value.

    `buttons` is ((label, value), ...); closing the window any
    other way (Esc, the X, Alt-F4) returns the LAST button's
    value -- for a lone OK that is the only answer anyway, and
    for confirm() the last button is Cancel, which is exactly
    the safe reading of "didn't say yes".

    Never raises: if construction fails for any reason, the
    caller still gets a dialog -- the stock messagebox -- and
    a return value. An error path that can itself error is
    worse than an ugly dialog.
    """
    fallback_value = buttons[-1][1] if buttons else None
    try:
        return _dialog_impl(master, title, message, details,
                            buttons, default_index, resizable)
    except Exception:
        pass
    # Construction (or the run) failed. Fall back to the stock
    # boxes, which need almost nothing from us to work.
    try:
        if details:
            message = "%s\n\n%s" % (message, details)
        if len(buttons) > 1:
            # Two-button case is confirm(): OK/Cancel maps onto
            # askokcancel, whose False is also our safe answer.
            return bool(messagebox.askokcancel(
                title, message, parent=_safe_parent(master)))
        messagebox.showerror(title, message,
                             parent=_safe_parent(master))
    except Exception:
        pass
    return fallback_value


def _safe_parent(master):
    """master if Tk will accept it as a parent, else None."""
    try:
        if master is not None and master.winfo_exists():
            return master
    except Exception:
        pass
    return None


def _dialog_impl(master, title, message, details, buttons,
                 default_index, resizable):
    tokens = _tokens()
    parent = _safe_parent(master)
    win = tk.Toplevel(parent) if parent is not None \
        else tk.Toplevel()
    result = {"value": buttons[-1][1] if buttons else None,
              "done": False}

    def close(value):
        if result["done"]:
            return
        result["value"] = value
        result["done"] = True
        try:
            win.grab_release()
        except Exception:
            pass
        try:
            win.destroy()
        except Exception:
            pass

    try:
        win.title(title or "")
        win.resizable(bool(resizable), bool(resizable))
        win.minsize(360, 140)
        if parent is not None:
            try:
                win.transient(parent)
            except Exception:
                pass

        body = ttk.Frame(win, padding=(16, 14, 16, 10))
        body.pack(fill="both", expand=True)

        # The plain sentence is the dialog. Everything else --
        # details, buttons -- supports it, so it gets the room,
        # the wrap, and first place in the reading order.
        msg = ttk.Label(body, text=message or "", justify="left",
                        anchor="nw", wraplength=460)
        msg.pack(fill="x", anchor="w")

        # -- details fold-out -------------------------------------
        # Built only when there IS detail, and packed only when
        # Nate asks for it: the default view stays one sentence
        # and one button, which is all a bad moment should ask
        # of him. The text is read-only but selectable, so he
        # can copy it into chat for Ghost.
        details_frame = None
        toggle_btn = None
        if details:
            details_frame = ttk.Frame(body)
            text_kwargs = {"wrap": "word", "height": 12,
                           "width": 68, "font": ("Consolas", 9),
                           "relief": "flat", "borderwidth": 1}
            if tokens.get("FEED_BG"):
                text_kwargs["background"] = tokens["FEED_BG"]
            if tokens.get("FEED_FG"):
                text_kwargs["foreground"] = tokens["FEED_FG"]
            text = tk.Text(details_frame, **text_kwargs)
            try:
                # Consolas is the Windows house mono font; where
                # it doesn't exist TkFixedFont is the honest
                # portable stand-in.
                text.configure(font="TkFixedFont")
            except tk.TclError:
                pass
            scroll = ttk.Scrollbar(details_frame,
                                   command=text.yview)
            text.configure(yscrollcommand=scroll.set)
            text.pack(side="left", fill="both", expand=True)
            scroll.pack(side="right", fill="y")
            text.insert("1.0", str(details))
            text.configure(state="disabled")
            # Keep a handle for the toggle (and for checks that
            # expand it programmatically).
            details_frame._text = text

            state = {"open": False}

            def toggle():
                if state["open"]:
                    details_frame.pack_forget()
                    toggle_btn.configure(text="Show details")
                    state["open"] = False
                else:
                    details_frame.pack(fill="both", expand=True,
                                       pady=(10, 0), after=msg)
                    toggle_btn.configure(text="Hide details")
                    state["open"] = True
                _refit(win)

            toggle_btn = ttk.Button(body, text="Show details",
                                    command=toggle)
            toggle_btn.pack(anchor="w", pady=(10, 0))
            # Exposed so tests/coordinators can drive the fold
            # without hunting through the widget tree.
            win._details_toggle = toggle
            win._details_frame = details_frame

        # -- buttons ----------------------------------------------
        btn_row = ttk.Frame(body)
        btn_row.pack(fill="x", pady=(14, 0))
        btn_widgets = []
        for label, value in buttons:
            btn = ttk.Button(btn_row, text=label,
                             command=lambda v=value: close(v))
            btn.pack(side="right", padx=(8, 0))
            btn_widgets.append(btn)
        # Buttons were packed right-to-left for the usual
        # OK-then-Cancel visual order; reverse so Tab walks in
        # the order Nate reads them.
        btn_widgets.reverse()

        # -- keyboard ----------------------------------------------
        # Enter means the default button, Esc means "get me out"
        # (the safe value). Both bound on the dialog itself so
        # they work wherever focus sits inside it.
        safe_value = buttons[-1][1] if buttons else None
        default_value = buttons[default_index][1]
        win.bind("<Return>", lambda _e: close(default_value))
        win.bind("<KP_Enter>", lambda _e: close(default_value))
        win.bind("<Escape>", lambda _e: close(safe_value))
        win.protocol("WM_DELETE_WINDOW", lambda: close(safe_value))

        _centre(win, parent if parent is not None else win)

        # Modality: grab + wait. grab_set can refuse (window not
        # yet viewable, odd master) -- a modeless dialog that
        # still waits is an acceptable degradation, a raised
        # TclError inside an error handler is not.
        try:
            win.deiconify()
            win.lift()
        except Exception:
            pass
        try:
            win.grab_set()
        except Exception:
            pass
        if 0 <= default_index < len(btn_widgets):
            default_btn = btn_widgets[default_index]
            try:
                default_btn.focus_set()
            except Exception:
                pass
            # Focus can lose a race with the grab/mapping on
            # some window managers; one deferred retry lands it
            # so Enter/Esc work from the keyboard immediately.
            def _refocus(btn=default_btn):
                try:
                    if btn.winfo_exists():
                        btn.focus_set()
                except Exception:
                    pass
            try:
                win.after(60, _refocus)
            except Exception:
                pass
        win.wait_window(win)
    except Exception:
        # Let _dialog's messagebox fallback take it from here,
        # but don't leak a half-built window on the way out.
        try:
            win.destroy()
        except Exception:
            pass
        raise
    return result["value"]


# -- public dialogs -----------------------------------------------------

def show_error(master, title, message, details=None):
    """Tell Nate something went wrong, in plain words.

    `message` is the sentence he reads; `details` (a traceback,
    an OS error, a path) rides folded away behind Show details
    for when Ghost needs it. Modal, Enter/Esc both close it.
    Never raises -- see _dialog.
    """
    # show_error is THE fallback of last resort for the whole
    # app, so its own fallback is messagebox.showerror, handled
    # inside _dialog; here we just give it the one-button shape.
    _dialog(master, title, message, details=details,
            buttons=(("OK", True),), default_index=0,
            resizable=True)
    return None


def show_info(master, title, message):
    """The same shell as show_error, for news that isn't bad.

    Kept separate (rather than a flag on show_error) so call
    sites read as what they are, and so the fallback inside
    _dialog can stay the simple error box.
    """
    try:
        _dialog_impl(master, title, message, None,
                     (("OK", True),), 0, False)
    except Exception:
        try:
            messagebox.showinfo(title, message,
                                parent=_safe_parent(master))
        except Exception:
            pass
    return None


def confirm(master, title, message, ok_label="OK",
            cancel_label="Cancel"):
    """Ask a yes/no question; True ONLY if Nate chose OK.

    Esc, the window X, a construction failure -- every other
    way out of this dialog is False. Callers use this before
    destructive things (clearing captures, overwriting a
    packet), and "didn't clearly say yes" must mean "don't".
    """
    try:
        return bool(_dialog(
            master, title, message, details=None,
            buttons=((ok_label, True), (cancel_label, False)),
            default_index=0, resizable=False))
    except Exception:
        # _dialog already never raises; this belt is here so a
        # future change there can't turn a confirm into a crash
        # at a destructive call site.
        return False


# -- empty states ---------------------------------------------------------

def empty_state(parent, title, body, glyph="◎"):
    """A placeholder that explains itself, for empty screens.

    Returns a ttk.Frame the CALLER packs/places -- this helper
    deliberately does no geometry management of its own, so it
    can sit in a tab, a pane, or a dialog without fighting the
    layout that owns it.

    Layout: the glyph large and quiet on top, the title under
    it, then the body -- what this screen is waiting for and
    what to do about it ("Waiting for your 3DS..." / "Launch a
    game with a Witness build and it will appear here.").
    Everything centred, generously padded, body wrapped at
    ~520px so the sentence stays readable on a wide window.
    """
    frame = ttk.Frame(parent, padding=(24, 32, 24, 32))

    # Styles: the theme lane's Title/Dim if they exist, plain
    # ttk if they don't. The fallbacks carry explicit fonts so
    # the hierarchy (big glyph, clear title, quieter body)
    # survives even on the stock theme.
    title_style = _style_or(frame, "Title.TLabel")
    dim_style = _style_or(frame, "Dim.TLabel")

    glyph_kwargs = {"text": glyph, "anchor": "center"}
    if dim_style != "TLabel":
        glyph_kwargs["style"] = dim_style
    glyph_lbl = ttk.Label(frame, **glyph_kwargs)
    try:
        glyph_lbl.configure(font=("TkDefaultFont", 36))
    except tk.TclError:
        pass
    glyph_lbl.pack(anchor="center", pady=(0, 10))

    title_kwargs = {"text": title, "anchor": "center",
                    "justify": "center", "wraplength": 520}
    if title_style != "TLabel":
        title_kwargs["style"] = title_style
        title_lbl = ttk.Label(frame, **title_kwargs)
    else:
        title_lbl = ttk.Label(frame, **title_kwargs)
        try:
            title_lbl.configure(font=("TkDefaultFont", 14, "bold"))
        except tk.TclError:
            pass
    title_lbl.pack(anchor="center", fill="x")

    body_kwargs = {"text": body, "anchor": "center",
                   "justify": "center", "wraplength": 520}
    if dim_style != "TLabel":
        body_kwargs["style"] = dim_style
    body_lbl = ttk.Label(frame, **body_kwargs)
    body_lbl.pack(anchor="center", fill="x", pady=(6, 0))

    # Retained for callers/checks that want to restyle or
    # reword the parts without walking the widget tree.
    frame._glyph_label = glyph_lbl
    frame._title_label = title_lbl
    frame._body_label = body_lbl
    return frame
