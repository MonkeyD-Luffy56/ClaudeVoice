"""Claude Voice desktop app: a pixel Claude mascot that lives on your screen and runs the assistant.

No terminal: start it with pythonw (see the desktop shortcut). Runs at a steady 60 fps (30 in light mode).
The mascot walks along the taskbar, hops onto and rides the window you are using, and
pays attention to what is on screen (locally, no tokens, see screen.py):
- videos: sits on the video's window and watches, eyes following the action, startled by cuts
- documents, code, terminals: sits and studies along, eyes following what changes
- music: grooves to it
- errors on screen make it worried; "congratulations" makes it cheer
It also shows what the assistant is doing (listening, thinking, talking) with speech bubbles.

Mouse: double-click = talk without the wake word, click = pet, drag = pick up and throw,
right-click = menu (pause listening, gestures, new conversation, quit).
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import math
import os
import queue
import random
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
import tkinter as tk
from collections import deque
from tkinter import ttk

from . import config, expressions, perf, persona, voices
from .identity import NAME
from .screen import idle_seconds
from .sprites import FEET, PT, H as SH, W as SW, build_frame
from . import stickers as _stickers
from PIL import ImageTk
from . import pixel32 as _pixel32
from . import camview, room
from .layered import LayeredWindow
from .rig import Rig

log = logging.getLogger("claude_voice.app")

KEY = "#FF00FE"  # transparent colour of the mascot window
FPS = config.FPS  # at most: 60, or 30 in light mode. _pace() picks how many are really needed
DT = 1 / FPS
_REST, _MOVE, _AWAY = 10, min(30, FPS), 4  # frames a second at rest, walking, and while hidden
user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi
user32.GetForegroundWindow.restype = wt.HWND
user32.GetAncestor.restype = wt.HWND
user32.GetAncestor.argtypes = [wt.HWND, ctypes.c_uint]
user32.WindowFromPoint.restype = wt.HWND
user32.WindowFromPoint.argtypes = [wt.POINT]
_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                  "Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow", "TopLevelWindowForOverflowXamlIsland"}

_REACT = {
    "video": ["Oh?", "Ooh, nice shot.", "!", "Wait, what?", "No way.", "Called it."],
    "study": ["Hmm…", "Oh, that's neat!", "Wait, go back.", "Really?"],
    "code": ["Hmm…", "Ooh, clever.", "Why though?", "Bold."],
    "music": ["♪", "♫", "♪ ♫"],
}


# How many rows each prop reaches above the head, so the speech bubble moves out of its way.
_PROP_ROOM = {"umbrella": 8, "balloon": 9, "kite": 11, "bubbles": 11, "bulb": 7, "question": 6, "dots": 3, "spark": 6, "partyhat": 5, "nightcap": 4,
              "headphones": 3, "bat": 6, "plane": 8, "poof": 2, "icecream": 3, "chai": 1}
_PROP_ACTS = ("chai", "icecream", "balloon", "bubbles", "yoyo", "cricket", "plane", "kite", "watering", "guitar",
              "camera", "umbrella")
_IDLE_ACTS = _PROP_ACTS + ("hum", "bounce", "spin", "sneeze", "exercise", "daydream", "lie", "dangle", "peekaboo",
              "sigh", "edgepeek", "trip", "dizzy", "sulk", "celebrate", "express")


# fitting things to do in its room between the furniture
_CALM = ("idle", "lookaround", "stretch", "yawn", "hum", "daydream", "chai", "guitar", "express", "tap")


class _Power(ctypes.Structure):
    _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte),
                ("saver", ctypes.c_ubyte), ("life", wt.DWORD), ("full", wt.DWORD)]


def power() -> tuple[bool | None, int | None]:
    """(plugged in?, battery percent), None where unknown (desktop PCs)."""
    st = _Power()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
        return None, None
    plugged = None if st.ac == 255 else bool(st.ac)
    pct = None if st.percent == 255 or st.flag & 128 else int(st.percent)
    return plugged, pct


# -- Windows helpers -------------------------------------------------------------
def work_area() -> tuple[int, int, int, int]:
    r = wt.RECT()
    user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
    return r.left, r.top, r.right, r.bottom


def cursor() -> tuple[int, int]:
    p = wt.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def window_rect(hwnd):
    if not hwnd or not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        return None
    cloaked = ctypes.c_int(0)
    dwmapi.DwmGetWindowAttribute(wt.HWND(hwnd), 14, ctypes.byref(cloaked), 4)  # DWMWA_CLOAKED
    if cloaked.value:
        return None
    r = wt.RECT()
    if dwmapi.DwmGetWindowAttribute(wt.HWND(hwnd), 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def make_overlay(win: tk.Misc) -> int:
    """Never take keyboard focus and stay out of the taskbar and Alt+Tab."""
    win.update_idletasks()
    hwnd = user32.GetAncestor(win.winfo_id(), 2)  # GA_ROOT
    ex = user32.GetWindowLongW(hwnd, -20)
    user32.SetWindowLongW(hwnd, -20, ex | 0x08000000 | 0x00000080)  # NOACTIVATE | TOOLWINDOW
    return hwnd


def _app_label(app: str) -> str:
    from .screen import _nice_app

    return _nice_app(app) if app else ""


def _sign(v: float) -> int:
    return (v > 0) - (v < 0)


# -- the mascot -------------------------------------------------------------------
class MangaBubble:
    """An anime/manga speech bubble: square box, bold ink outline, hard drop shadow, and a pointed
    tail aimed at the speaker. Drawn on a canvas in its own see-through window."""

    INK, PAPER, SHADOW = "#16161F", "#FFFFFF", "#2E3A78"

    def __init__(self, win: tk.Toplevel, sf: float) -> None:
        self.win = win
        self.sf = sf
        win.config(bg=KEY)
        win.attributes("-transparentcolor", KEY)
        self.canvas = tk.Canvas(win, bg=KEY, highlightthickness=0, bd=0)
        self.canvas.pack()
        self.font = ("Segoe UI Semibold", 10)
        self.wrap = int(250 * sf)
        self.text = ""
        self.tail_x: float | None = None

    def config(self, text: str) -> None:
        self.text = text
        self._draw()

    def cget(self, _name: str) -> str:
        return self.text

    def aim(self, x: float) -> None:
        """Point the tail at x (pixels from the bubble's left edge)."""
        if self.tail_x is None or abs(x - self.tail_x) >= 1:
            self.tail_x = x
            self._draw()

    def _draw(self) -> None:
        c, k = self.canvas, max(1.0, self.sf)
        c.delete("all")
        padx, pady, line, shadow, tail = round(12 * k), round(8 * k), max(2, round(2.5 * k)), round(4 * k), round(12 * k)
        t = c.create_text(0, 0, text=self.text, anchor="nw", width=self.wrap, font=self.font, fill=self.INK,
                          justify="left")
        x0, y0, x1, y1 = c.bbox(t) or (0, 0, 10, 10)
        bw, bh = (x1 - x0) + 2 * padx, (y1 - y0) + 2 * pady
        o = line  # keep the outline inside the canvas
        W, H = bw + shadow + 2 * o, bh + tail + shadow + 2 * o
        c.config(width=W, height=H)
        tx = min(max((self.tail_x if self.tail_x is not None else bw / 2), 3 * padx), bw - 3 * padx) + o
        base = (tx - 9 * k, o + bh), (tx + 7 * k, o + bh)
        tip = (tx - 2 * k, o + bh + tail)
        # hard shadow first, then the paper, then the ink
        c.create_rectangle(o + shadow, o + shadow, o + bw + shadow, o + bh + shadow, fill=self.SHADOW, width=0)
        c.create_polygon(base[0][0] + shadow, base[0][1], base[1][0] + shadow, base[1][1], tip[0] + shadow,
                         tip[1] + shadow, fill=self.SHADOW, width=0)
        c.create_rectangle(o, o, o + bw, o + bh, fill=self.PAPER, outline=self.INK, width=line)
        c.create_polygon(base[0][0], base[0][1] - line, base[1][0], base[1][1] - line, tip[0], tip[1],
                         fill=self.PAPER, outline=self.INK, width=line)
        c.create_line(base[0][0] + line, o + bh, base[1][0] - line + 1, o + bh, fill=self.PAPER, width=line + 1)
        c.move(t, o + padx - x0, o + pady - y0)
        c.tag_raise(t)


_voice_box: dict = {}


def voice_window(root: tk.Tk, mascot, holder: dict) -> None:
    """Pick a voice, stir in a second one, and set pitch, size and speed; heard from the next sentence."""
    if (w := _voice_box.get("win")) is not None and w.winfo_exists():
        w.deiconify()
        w.lift()
        return
    if not config.NATURAL_VOICE:
        mascot.say("Light mode uses the online voice." if config.LIGHT else
                   "My offline voice is turned off (CLAUDE_VOICE_NATURAL_VOICE=0).", 4)
        return
    win = _voice_box["win"] = tk.Toplevel(root)
    win.title(f"{NAME}'s voice")
    win.attributes("-topmost", True)
    win.resizable(False, False)
    win.columnconfigure(1, weight=1)
    cur = voices.current()
    names = list(voices.PRESETS) if voices.kokoro_installed() else []
    if voices.chatterbox_installed():
        names.append(voices.CHATTERBOX)
    extras = {"None": "", **{voices.label(v): v for v in voices.EXTRAS}}
    preset = tk.StringVar(value=cur["preset"])
    extra = tk.StringVar(value=next(k for k, v in extras.items() if v == cur["extra"]))
    nums = {k: tk.DoubleVar(value=cur[k]) for k in ("amount", "pitch", "size", "speed")}
    shown = {k: tk.StringVar() for k in nums}
    tuning: list = []  # widgets that only work for the blends
    job: dict = {"id": None}

    def refresh() -> None:
        shown["amount"].set(f"{nums['amount'].get() * 100:.0f}%")
        shown["pitch"].set(f"{nums['pitch'].get():+.1f}")
        shown["size"].set(f"{nums['size'].get():.2f}")
        shown["speed"].set(f"{nums['speed'].get():.2f}x")
        on = preset.get() != voices.CHATTERBOX
        for widget in tuning:
            state = ("readonly" if isinstance(widget, ttk.Combobox) else "normal") if on else "disabled"
            widget.config(state=state)

    def apply() -> None:
        if job["id"]:
            win.after_cancel(job["id"])
            job["id"] = None
        voice = {"preset": preset.get(), "extra": extras[extra.get()],
                 **{k: round(v.get(), 2) for k, v in nums.items()}}
        config.save_setting("voice", voice)
        if (a := holder.get("a")):
            a.speaker.set_voice(voices.current())

    def changed(_e=None) -> None:
        refresh()
        if job["id"]:
            win.after_cancel(job["id"])
        job["id"] = win.after(400, apply)

    def picked(_e=None) -> None:
        fresh = voices.preset(preset.get())
        extra.set("None")
        for k, v in nums.items():
            v.set(fresh[k])
        changed()

    def mixed(_e=None) -> None:
        if extras[extra.get()] and not nums["amount"].get():
            nums["amount"].set(0.3)
        changed()

    def preview() -> None:
        apply()
        a = holder.get("a")
        if a is None or a.speaker.natural is None or not a.speaker.natural.ready:
            mascot.say("That voice is still loading, try again in a moment.", 3)
            return
        a._say_async("Hey, it's me. Honestly, I think this voice suits me. What do you reckon?")

    def close() -> None:
        if job["id"]:
            apply()
        win.destroy()

    tk.Label(win, text="Voice").grid(row=0, column=0, sticky="w", padx=(14, 8), pady=(12, 4))
    combo = ttk.Combobox(win, textvariable=preset, values=names, state="readonly", width=28)
    combo.grid(row=0, column=1, columnspan=2, sticky="we", padx=(0, 14), pady=(12, 4))
    combo.bind("<<ComboboxSelected>>", picked)
    tk.Label(win, text="Mix in").grid(row=1, column=0, sticky="w", padx=(14, 8), pady=4)
    stir = ttk.Combobox(win, textvariable=extra, values=list(extras), state="readonly", width=28)
    stir.grid(row=1, column=1, columnspan=2, sticky="we", padx=(0, 14), pady=4)
    stir.bind("<<ComboboxSelected>>", mixed)
    tuning.append(stir)
    for row, (key, text, lo, hi, step) in enumerate((("amount", "Mix amount", 0, 1, 0.05),
                                                     ("pitch", "Pitch", -6, 10, 0.5),
                                                     ("size", "Small voice", 0.85, 1.25, 0.01),
                                                     ("speed", "Speed", 0.7, 1.4, 0.05)), 2):
        tk.Label(win, text=text).grid(row=row, column=0, sticky="w", padx=(14, 8))
        s = tk.Scale(win, from_=lo, to=hi, resolution=step, orient="horizontal", length=210, showvalue=False,
                     variable=nums[key], command=changed)
        s.grid(row=row, column=1, sticky="we")
        tk.Label(win, textvariable=shown[key], width=6, anchor="e").grid(row=row, column=2, padx=(4, 14))
        tuning.append(s)
    buttons = tk.Frame(win)
    buttons.grid(row=6, column=0, columnspan=3, sticky="we", padx=14, pady=(8, 12))
    tk.Button(buttons, text="Hear it", command=preview).pack(side="left")
    tk.Button(buttons, text="Reset sliders", command=picked).pack(side="right")
    win.protocol("WM_DELETE_WINDOW", close)
    refresh()
    win.update_idletasks()
    x = max(0, min(int(mascot.x) - win.winfo_width() // 2, root.winfo_screenwidth() - win.winfo_width()))
    y = max(0, int(mascot.y) - FEET * mascot.S - win.winfo_height() - 60)
    win.geometry(f"+{x}+{y}")


def scale_for(size: float) -> int:
    """Screen pixels per mascot grid pixel for a size setting (1 = the original size)."""
    dpi = user32.GetDpiForSystem() if hasattr(user32, "GetDpiForSystem") else 96
    return max(2, round(5 * size * dpi / 96))


_ARROW = ("X.........", "XX........", "XOX.......", "XOOX......", "XOOOX.....", "XOOOOX....", "XOOOOOX...", "XOOOOOOX..",
          "XOOOOXXXX.", "XOXOOX....", "XX.XOOX...", "X...XOOX..", "....XXX...")


class HerPointer:
    """Her own pointer, shown for a moment where her hands pressed or scrolled (hands.py). Clicks go through it, it never
    takes focus, and your mouse pointer is not involved."""

    def __init__(self, root: tk.Misc, scale: int) -> None:
        import numpy as np

        k = max(2, scale // 2)
        colours = {"X": (61, 31, 42, 255), "O": (74, 138, 238, 255)}  # dark violet outline, orange (BGRA)
        img = np.zeros((len(_ARROW) * k, len(_ARROW[0]) * k, 4), np.uint8)
        for r, row in enumerate(_ARROW):
            for c, ch in enumerate(row):
                if ch in colours:
                    img[r * k:(r + 1) * k, c * k:(c + 1) * k] = colours[ch]
        self.img = img  # fully opaque pixels or fully clear: already premultiplied
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.update_idletasks()
        self.hwnd = user32.GetAncestor(self.win.winfo_id(), 2)
        user32.SetWindowLongW(self.hwnd, -20, user32.GetWindowLongW(self.hwnd, -20) | 0x08000000 | 0x80 | 0x20 | 0x8)
        self.layer = LayeredWindow(self.hwnd)
        self._job = None

    def show(self, x: int, y: int) -> None:
        if self.layer.show(self.img, int(x), int(y)):
            user32.ShowWindow(self.hwnd, 4)  # shown, not activated (on top: -topmost)
        if self._job:
            self.win.after_cancel(self._job)
        self._job = self.win.after(1100, self.hide)

    def hide(self) -> None:
        self._job = None
        user32.ShowWindow(self.hwnd, 0)


class Mascot:
    at_desk = False  # (defaults, also for tests that make one without __init__)
    desk = None
    deskdisplay = None  # the desk mascot's screens as a display for the cursor (deskdisplay.DeskDisplay)
    catcher = None
    browser = None  # the desk mascot's small browser (deskbrowser.DeskBrowser), while a page is open
    desk_drag = False

    def __init__(self, root: tk.Tk, scale: int, actions: dict, screen=None) -> None:
        self.root = root
        self.S = scale
        self.sf = scale / 5
        self.actions = actions
        self.screen = screen  # ScreenWatcher, or None
        self.w, self.h = SW * scale, SH * scale
        self.top_pad = 0  # extra room above, for the taller sticker art to bounce in
        self.half = 5 * scale  # half the width of the feet
        self.g = 0.9 * self.sf

        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.config(bg=KEY)
        # the 32-bit critter moves on a rig and is shown with soft edges; the other looks are flipbooks
        self.rig = Rig() if config.PIXEL_BITS == "32" and (
            config.MASCOT_STYLE == "pixel" or not _stickers.available()) else None
        self.layer: LayeredWindow | None = None
        if self.rig is None:
            root.attributes("-transparentcolor", KEY)
        self.canvas = tk.Canvas(root, width=self.w, height=self.h, bg=KEY, highlightthickness=0, bd=0, cursor="hand2")
        self.canvas.pack()
        self.sprite = self.canvas.create_image(0, 0, anchor="nw")
        self.cache: dict[tuple, tk.PhotoImage] = {}
        self.shown_key = None
        # the user's own sticker art, if it's there (MASCOT_STYLE=pixel for the old pixel critter)
        self.stick = None
        self.anim = None  # animation state for the sticker art
        self.sticker_top = 0  # pixels from the window's top to the top of the drawn pose
        if config.MASCOT_STYLE != "pixel" and _stickers.available():
            try:
                self.stick = _stickers.Stickers(int(17 * scale), KEY)
                self.canvas.itemconfig(self.sprite, anchor="s")
                self.top_pad = 8 * scale
                self.h += self.top_pad
                self.canvas.config(height=self.h)
            except Exception:
                log.exception("Couldn't load the mascot art; using the pixel mascot")

        self.bubble = tk.Toplevel(root)
        self.bubble.overrideredirect(True)
        self.bubble.attributes("-topmost", True)
        self.label = MangaBubble(self.bubble, self.sf)
        self.bubble.withdraw()
        self.bubble_until: float | None = 0.0
        self.bubble_shown = False
        self.bubble_pos = None

        self.menu = tk.Menu(root, tearoff=0)
        self.listening_var = tk.BooleanVar(value=True)
        self.gestures_var = tk.BooleanVar(value=config.GESTURES_ON_START)
        self.watching_var = tk.BooleanVar(value=True)
        if "hub" in actions:
            self.menu.add_command(label="Open JuniperAI   Ctrl+Alt+J", command=actions["hub"])
        self.menu.add_command(label="Talk to me", command=actions["listen"])
        if "type" in actions:
            self.menu.add_command(label=f"Chat with {NAME}…   Ctrl+Alt+C", command=actions["type"])
        if "compact" in actions:
            self.menu.add_command(label="Small chat window", command=actions["compact"])
        self.menu.add_checkbutton(label=f"Listening for \"{NAME}\"", variable=self.listening_var,
                                  command=lambda: actions["listening"](self.listening_var.get()))
        self.menu.add_checkbutton(label="Hand gestures", variable=self.gestures_var,
                                  command=lambda: actions["gestures"](self.gestures_var.get()))
        self.gestures = None  # the assistant's hand tracking, once it's loaded
        self.camera: camview.CameraView | None = None
        self.camera_var = tk.BooleanVar(value=bool(config.setting("camera_view", config.CAMERA_VIEW)))
        self.menu.add_checkbutton(label="Show webcam in the corner", variable=self.camera_var,
                                  command=lambda: config.save_setting("camera_view", self.camera_var.get()))
        self.hand_speed_var = tk.DoubleVar(value=float(config.setting("gesture_speed", 1.0)))
        pace = tk.Menu(self.menu, tearoff=0)
        for label, value in (("Slow", 0.65), ("Normal", 1.0), ("Fast", 1.5)):
            pace.add_radiobutton(label=label, value=value, variable=self.hand_speed_var,
                                 command=lambda: config.save_setting("gesture_speed", self.hand_speed_var.get()))
        self.menu.add_cascade(label="Hand cursor speed", menu=pace)
        self.menu.add_checkbutton(label="Watch my screen with me", variable=self.watching_var)
        self.comment_var = tk.StringVar(value=str(config.setting("commentary", config.COMMENTARY_DEFAULT)))
        talk = tk.Menu(self.menu, tearoff=0)
        for label, mode in (("Off", "off"), ("Sometimes", "sometimes"), ("Often", "often")):
            talk.add_radiobutton(label=label, value=mode, variable=self.comment_var,
                                 command=lambda: actions["commentary"](self.comment_var.get()))
        self.menu.add_cascade(label="Comment on what I'm doing", menu=talk)
        self.ambient_var = tk.BooleanVar(value=bool(config.setting("ambient", False)))
        self.menu.add_checkbutton(label=f"Answer without \"{NAME}\"", variable=self.ambient_var,
                                  command=lambda: actions["ambient"](self.ambient_var.get()))
        self.drafts_var = tk.BooleanVar(value=bool(config.setting("drafts", True)))
        self.menu.add_checkbutton(label="Draft replies in my chats", variable=self.drafts_var,
                                  command=lambda: actions["drafts"](self.drafts_var.get()))
        self.library: expressions.Library | None = None  # set once the assistant is loaded
        self.expression, self.expression_at, self.expression_until = None, 0.0, 0.0
        self.own_var = tk.BooleanVar(value=bool(config.setting("own_time", True)))
        self.starts_var = tk.BooleanVar(value=bool(config.setting("starts", True)))
        self.quiet_var = tk.BooleanVar(value=bool(config.setting("quiet_hours", config.QUIET_HOURS)))
        self.upgrade_var = tk.BooleanVar(value=bool(config.setting("self_upgrades", True)))
        self.reach_var = tk.BooleanVar(value=config.setting("reach", "voice") == "writing")
        self.room_var = tk.BooleanVar(value=bool(config.setting("room", True)))
        self.room: room.Room | None = None  # set once the assistant is loaded
        self.room_view: room.RoomView | None = None
        self.panels = None  # panels.PanelView, once a document has been opened
        self.job, self.job_at = "", "desk"  # real work going on in the background, and where in the room it does it
        self.presented = 0.0  # when it last walked over to a document panel
        self.visit_next = ""  # a piece of furniture it wants to go to
        self.seat = (0.0, 0.0)  # (x, height) of the seat it's on
        self.lift = 0.0  # how far above the floor it sits
        self.books = 0  # notes in its notebook
        self.heart = None  # what it feels (heart.py), once the assistant is there
        self.loudness = lambda: None  # how loud its voice is right now (speech.Speaker.loudness)
        if "own_time" in actions:
            own = tk.Menu(self.menu, tearoff=0)
            own.add_checkbutton(label="Reflect and explore on its own (uses some of your Claude plan)",
                                variable=self.own_var, command=lambda: actions["own_time"](self.own_var.get()))
            self.budget_var = tk.IntVar(value=config.setting("own_sessions", config.OWN_SESSIONS))
            much = tk.Menu(own, tearoff=0)
            for label, n in (("A little (up to 2 sessions a day)", 2), ("Normal (up to 4)", 4), ("A lot (up to 8)", 8)):
                much.add_radiobutton(label=label, value=n, variable=self.budget_var,
                                     command=lambda: config.save_setting("own_sessions", self.budget_var.get()))
            own.add_cascade(label="How much it does on its own", menu=much)
            own.add_command(label="Explore something now", command=actions["explore"])
            if "window" in actions:
                win = tk.Menu(own, tearoff=0)
                self.window_vars = {k: tk.BooleanVar(value=bool(config.setting(k, d))) for k, d in
                                    (("her_window", True), ("window_hidden", False), ("window_paused", False))}
                win.add_checkbutton(label="Let it watch and read in its own window", variable=self.window_vars["her_window"],
                                    command=lambda: actions["window"]("on", self.window_vars["her_window"].get()))
                win.add_checkbutton(label="Hide its window (it carries on)", variable=self.window_vars["window_hidden"],
                                    command=lambda: actions["window"]("hide", self.window_vars["window_hidden"].get()))
                win.add_checkbutton(label="Pause it", variable=self.window_vars["window_paused"],
                                    command=lambda: actions["window"]("pause", self.window_vars["window_paused"].get()))
                win.add_command(label="Let me use it", command=lambda: actions["window"]("yours", True))
                win.add_command(label="Give it back", command=lambda: actions["window"]("yours", False))
                win.add_command(label="Stop what it's watching", command=lambda: actions["window"]("stop", True))
                own.add_cascade(label="Its window", menu=win)
            if "curious" in actions:
                own.add_command(label="What is it curious about?", command=actions["curious"])
            if "together" in actions:
                own.add_command(label="What do we share?", command=actions["together"])
            if "projects" in actions:
                own.add_cascade(label="Its own projects", menu=actions["projects"](own))
            if "changes" in actions:
                own.add_cascade(label="Its improvements to the app", menu=actions["changes"](own))
            if "abilities" in actions:
                own.add_command(label="What can it do, and what needs my yes?", command=actions["abilities"])
            own.add_command(label="Open its workshop", command=actions["notebook"])
            own.add_command(label="How is it feeling?", command=self._feelings)
            own.add_separator()
            own.add_checkbutton(label="Start conversations (a few a day)", variable=self.starts_var,
                                command=lambda: actions["starts"](self.starts_var.get()))
            own.add_checkbutton(label="Quiet hours, 11 pm to 8 am (or say other times)", variable=self.quiet_var,
                                command=lambda: actions["quiet"](self.quiet_var.get()))
            own.add_checkbutton(label="Write to me instead of speaking when it starts something", variable=self.reach_var,
                                command=lambda: config.save_setting("reach", "writing" if self.reach_var.get() else "voice"))
            own.add_checkbutton(label="Let it apply its own tested improvements by itself", variable=self.upgrade_var,
                                command=lambda: config.save_setting("self_upgrades", self.upgrade_var.get()))
            own.add_checkbutton(label="Show its corner of the desktop", variable=self.room_var,
                                command=lambda: config.save_setting("room", self.room_var.get()))
            self.menu.add_cascade(label=f"{NAME}'s own time", menu=own)
            self.faces = tk.Menu(self.menu, tearoff=0, postcommand=self._list_faces)
            self.menu.add_cascade(label="Expressions", menu=self.faces)
        if "documents" in actions:
            self.menu.add_cascade(label="Documents", menu=actions["documents"](self.menu))
        self.menu.add_command(label="Dance!", command=lambda: self.trick("dance"))
        self.menu.add_command(label="Size…", command=self._size_dialog)
        if "voice" in actions:
            self.menu.add_command(label="Voice…", command=actions["voice"])
        self.size_win = None
        if "phone" in actions:
            self.menu.add_command(label="Connect phone…", command=actions["phone"])
        if "her_chrome" in actions:
            self.menu.add_command(label="Open her Chrome (sign her in)…", command=actions["her_chrome"])
        if "backups" in actions:
            self.menu.add_cascade(label="Memory backups", menu=actions["backups"](self.menu))
        self.menu.add_command(label="New conversation", command=actions["reset"])
        self.perf_var = tk.StringVar(value=config.PERFORMANCE)
        power_menu = tk.Menu(self.menu, tearoff=0)
        auto = "light" if perf.weak() else "full"
        for label, mode in ((f"Auto ({auto} on this PC)", "auto"), ("Full", "full"), ("Light (for slower PCs)", "light")):
            power_menu.add_radiobutton(label=label, value=mode, variable=self.perf_var,
                                       command=lambda: actions["performance"](self.perf_var.get()))
        if "performance" in actions:
            self.menu.add_cascade(label="Performance (restarts me)", menu=power_menu)
        self.menu.add_separator()
        self.menu.add_command(label="Quit JuniperAI", command=actions["quit"])

        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Double-Button-1>", lambda e: actions["listen"]())
        self.canvas.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))

        self.own = {make_overlay(root), make_overlay(self.bubble)}
        self.own_rects: list[tuple[int, int, int, int]] = []  # read by the screen watcher thread
        self.wa = work_area()
        self.screen_wh = (user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))
        self.x = float(self.wa[2] - 160 * self.sf)
        self.y = float(self.wa[3])
        self.vx = self.vy = 0.0  # speeds are in pixels per 1/30 s
        self.dt = DT
        self.k = DT * 30  # how many 1/30 s the current frame lasts (0.5 at 60 fps)
        self.walk_v = 0.0  # eased walking speed
        self.walked = 0.0  # pixels walked in this frame
        self.held_at = (self.x, self.y)
        self.bubble_off: float | None = None  # the bubble's height above the feet, eased
        self.mode = "ground"  # ground, crouch (about to jump), air, held, wall (on a side edge), hang (from the top)
        # the screen's edges: splats and bumps, climbing a side (the screen's or a window's), hanging from the top
        self.climb: dict | None = None  # {"kind": "screen"/"window", "to": y, "top": bool, "hwnd", "edge"} while climbing
        self.wall_side, self.wall_until, self.hang_until = 1, 0.0, 0.0
        self.bump_t = self.bonk_t = -9.0
        self.skid_v = self.impact = 0.0
        self.bounces = 0
        self.climb_hwnd = None  # the window she's walking over to climb
        self.after_land = ""  # a trick asked for while she was up a wall or in the air
        self.trail: deque = deque(maxlen=12)  # (time, x, y) while held: how fast the mouse really threw her
        self.launch = None  # (vx, vy, target) used when the crouch ends
        self.crouch_t = 0.0
        self.platform = None  # hwnd we stand on, None = taskbar
        self.plat_prev = None
        self.jump_target = None
        self.ignore = None
        self.last_fg = None
        self.facing = -1
        self.activity, self.act_until, self.target_x = "idle", 0.0, self.x
        self.act_start = time.monotonic()
        self.astate = "idle"  # what the assistant is doing
        self.listen_until = 0.0
        self.last_event = time.monotonic()
        self.blink_at, self.blink_until = time.monotonic() + 3, 0.0
        self.happy_until = self.startle_until = self.worried_until = self.cheer_until = 0.0
        self.react_at = time.monotonic() + 40  # next time it may comment on what you watch
        self.wave_at = 0.0
        self.land_t = -1.0
        self.look = 0
        self.look_y = 0
        # feelings and spontaneity
        now0 = time.monotonic()
        self.emotion, self.emotion_until = "neutral", 0.0  # its mood while talking
        self.emotion_at, self.think_at, self.idle_expression = 0.0, 0.0, "pondering"
        self.idea_until = 0.0
        self.prop_room = 0  # rows a prop takes above its head
        self.blush_until = self.dizzy_until = self.annoyed_until = self.sad_until = 0.0
        self.last_touch = now0  # last time you petted, threw or clicked it
        self.affection = 0.5
        self.thought_at = now0 + random.uniform(60, 150)
        self.fidget, self.fidget_until, self.fidget_at = "", 0.0, now0 + 3
        self.pet_hits: list[float] = []
        self.pet_dir = 0
        self.pet_react_at = 0.0
        self.prev_cursor = cursor()
        self.whoosh_at = 0.0
        self.throws: list[float] = []
        self.hops_left = 0
        self.after_walk = ""
        self.trip_at = 0.0
        self.away = False
        self.plugged, _ = power()
        self.power_checked = now0
        self.low_batt_said = 101
        self.glance_until = 0.0
        self.mouth = ""
        self.mouth_at = 0.0
        self.scr = None  # latest ScreenState
        self.seen_cut = 0.0
        self.seen_mood = 0.0
        self.hidden = False
        self.housed = False  # inside the JuniperAI window (hub.py) instead of on the desktop
        self.desk = None  # the desk mascot link (deskbuddy.DeskBuddy), if it's on
        self.at_desk = False  # visiting the desk mascot's screens: not on the desktop meanwhile
        self.house_said: tuple[str, float | None] = ("", 0.0)  # what she's saying there, and until when
        self.house_spot = ""  # the piece of furniture she's at, in the app's room
        self._frame = None
        self.theater = False  # full-screen video: sit in the corner and watch
        self.jump_after_action = 0.0
        self.grab = None
        self.held_moved = False
        self.drag_v = (0.0, 0.0)
        self.placed = None
        self.pace = FPS  # frames a second right now
        self.due: dict[str, float] = {}  # when each regular check comes round again
        self.job_id = ""  # the next _tick, so an event can bring it forward
        self.sharp_timer, self.frame_logs = False, 0
        self.lively_until = 0.0
        self.in_room = False
        self.recent_acts: deque[str] = deque(maxlen=4)
        self.did: dict[str, float] = {}
        self.camera_shown = None  # the webcam picture on show
        self.ready = False  # assistant loaded
        self.phone_state: dict = {"astate": "idle", "activity": "idle", "kind": "", "app": "", "ready": False}
        if self.rig is not None:
            root.geometry(f"{self.w}x{self.h}+{int(self.x - self.w / 2)}+{int(self.y - FEET * self.S)}")
            root.update_idletasks()
            self.layer = LayeredWindow(user32.GetAncestor(root.winfo_id(), 2))
        self.next_frame = self.last_tick = time.perf_counter()
        self.work = [time.perf_counter(), 0, 0.0]  # since when, frames, seconds of work: for the log
        self.job_id = self.root.after(1, self._tick)

    # -- assistant events -----------------------------------------------------
    def on_event(self, kind: str, data: str = "") -> None:
        now = time.monotonic()
        self.last_event = now
        self._wake()
        if self.activity == "sleep":
            self._set_activity("idle", 2)
        if kind == "loading":
            self.say("Waking up…", None)
        elif kind == "listening":
            self.astate = "listening"
            self.listen_until = now + config.FOLLOW_UP_SECONDS
            self.say("Listening…", config.FOLLOW_UP_SECONDS)
            self._hop(5)
        elif kind == "heard":
            self.say(f"“{data}”", 3)
        elif kind == "thinking":
            self.astate, self.think_at = "thinking", now
            self.say("Thinking…", None)
        elif kind == "acting":
            self.astate = "acting"
            self.jump_after_action = now + 1.8
        elif kind == "speaking":
            if self.astate == "thinking":
                self.idea_until = now + 1.2
            self.astate = "speaking"
            self.say(data, None)
        elif kind == "mood":
            if data != self.emotion or now > self.emotion_until:
                self._feel(data, now)
            self.emotion_until = now + 1e9
        elif kind == "speech_done":
            if self.astate in ("speaking", "acting"):
                self.astate = "idle"
            if self.emotion_until > now + 6:
                self.emotion_until = now + 6  # the feeling lingers a moment
            self.bubble_until = now + max(2.5, min(8.0, len(self.label.cget("text")) / 18))
        elif kind == "idle":
            self.astate = "idle"
            if self.bubble_until is None:
                self.bubble_until = now + 1.5
        elif kind == "express":
            self.express(data)
        elif kind == "visit":
            self.visit_next, self.act_until = data, 0.0
        elif kind == "note":  # something to read, not to hear
            self.say(data, 45)
        elif kind == "trick":
            self.trick(data)
        elif kind == "desk_back":
            self.back_from_desk(int(data or -1))
        elif kind == "error":
            self.astate = "idle"
            self.say("⚠ " + data, 10)

    def express(self, name: str, seconds: float = 0.0) -> bool:
        """Play an expression from the library on top of whatever it's doing."""
        spec = self.library.get(name) if self.library else expressions.BUILTIN.get(name)
        if spec is None:
            return False
        self.expression, self.expression_at = spec, time.monotonic()
        self.expression_until = self.expression_at + (seconds or (max(4.0, spec["duration"]) if spec["loop"] else spec["duration"]))
        return True

    def _list_faces(self) -> None:
        self.faces.delete(0, "end")
        for name in (self.library.names() if self.library else expressions.BUILTIN):
            self.faces.add_command(label=name.capitalize(), command=lambda n=name: self.express(n))

    def _layer(self, f: dict, spec: dict, seconds: float, now: float, keep_mouth: bool = False) -> None:
        """Put an expression's current step over pose f."""
        step = expressions.at(spec, seconds)
        if step is None:
            return
        if keep_mouth and f.get("mouth"):
            step.pop("mouth", None)
        f.update(step)
        if "prop" in step:
            f["pframe"] = min(2, int(now * 2.5) % 4) if step["prop"] == "dots" else int(now * 3) % 2

    def _feel(self, mood: str, now: float) -> None:
        """A new mood: react to it once with the body (a hop for excitement, a jolt for surprise)."""
        self.emotion, self.emotion_at = mood, now
        if mood in ("excited", "proud") and self.mode == "ground":
            self._hop(6)
        elif mood == "surprised":
            self.startle_until = now + 0.5
            self._hop(4)
        elif mood in ("happy", "playful", "amused"):
            self.blush_until = now + 2

    def waved(self) -> None:
        """You waved at the webcam: she says hi and comes over to your cursor (or stays put in her app)."""
        self._wake()
        self.say(random.choice(("Hi!", "Hello!", "Hi, coming!")), 2.0)
        if self.housed:
            self._set_activity("wave", 1.6)
        else:
            self.trick("come")

    def get_down(self) -> bool:
        """Off a wall or the top of the screen, so whatever comes next starts from the air. True if she was up there."""
        if self.mode == "wall":
            self._leap(-self.wall_side)
            return True
        if self.mode == "hang":
            self._let_go(self.facing * 0.5 * self.sf)
            return True
        return False

    # -- visiting the desk mascot ------------------------------------------------------
    def desk_side(self) -> int:
        """Which side of the PC screen the desk mascot is on (its display, if it's on; else the right)."""
        r = self.deskdisplay.area() if self.deskdisplay is not None else None
        return -1 if r is not None and r[2] <= self.screen_wh[0] / 2 else 1

    def go_desk(self, drop_at: tuple[float, float] | None = None, linger: float | None = None) -> bool:
        """Hop off the PC screen onto the desk mascot's two screens, where the board draws her walking about over
        its eyes (they stay where they are); dropped there, she lands where you let go. Not while a video's on."""
        from .deskshow import DeskWalker

        if self.at_desk or self.housed or self.desk is None or not self.desk.linked or self.desk.busy in ("video", "visit"):
            return False
        side = self.desk_side()
        desk = self.desk
        visit = DeskWalker(state=lambda: {"astate": self.astate, "emotion": self.emotion}, enter=-side,
                           linger=linger or (90.0 if drop_at else random.uniform(25, 45)),
                           tab=lambda: desk.showing == "tab", drop_at=drop_at)
        if self.desk.play(visit):
            return False
        self.at_desk = True
        self.did["desk"] = time.monotonic()
        self.root.withdraw()
        self.bubble.withdraw()
        self.bubble_shown = False
        self.mode, self.vx, self.vy, self.platform, self.climb, self.skid_v = "ground", 0.0, 0.0, None, None, 0.0
        self._set_activity("desk", 1e9)
        log.info("Juniper hopped over to the desk mascot")
        return True

    def back_from_desk(self, side: int, at: tuple[float, float] | None = None) -> None:
        """Back from the desk mascot: she pops in at the side of the screen nearer it (or, carried back, where
        you let go of her, and falls from there)."""
        if not self.at_desk:
            return
        self.at_desk = False
        lo, hi = self.wa[0] + self.half, self.wa[2] - self.half
        self.x = lo if side < 0 else hi
        self.y, self.mode, self.vx, self.vy = self.wa[3], "ground", 0.0, 0.0
        if at is not None:
            self.x, self.y, self.mode = max(lo, min(hi, at[0])), min(self.wa[3], at[1]), "air"
            self.bounces, self.impact, self.jump_target = 0, 0.0, None
        self.placed = self.shown_key = None
        if not self.hidden and not self.housed:
            self.root.deiconify()
        self._set_activity("idle", 1.5)
        self._hop(5)

    def trick(self, name: str) -> None:
        now = time.monotonic()
        if self.at_desk:  # whatever it is, first she comes back from the desk mascot
            if name in ("come", "desk_back") and self.desk is not None:
                self.desk.leave()
            return
        if name == "desk_back":
            return  # she's already here
        if name == "desk_tab":  # a page opened on its left screen: she goes along, under the two small eyes
            self.go_desk()
            return
        if name == "desk":
            if not self.go_desk():
                self.say("The desk mascot isn't free right now." if self.desk is not None and self.desk.linked
                         else "I can't see the desk mascot: is it plugged in?", 4)
            return
        if name in ("dance", "sleep") and (self.get_down() or self.mode == "air"):
            self.after_land = name  # once she's down
            self.last_event = now
            return
        self.get_down()
        if name == "dance":
            self._set_activity("dance", 5)
        elif name == "sleep":
            self._set_activity("sleep", 90)
            self.say("z z z", None)
        elif name == "come":
            cx, cy = cursor()
            hw = user32.GetAncestor(user32.WindowFromPoint(wt.POINT(cx, cy)), 2)
            if hw and hw not in self.own and self._jump_to(hw, near=cx):
                return
            self._set_activity("walk", 8)
            self.target_x = cx
            if self.platform is not None:
                self._drop_down()
        self.last_event = now

    def say(self, text: str, seconds: float | None) -> None:
        if self.at_desk:  # she's on the desk mascot's screens; her voice still plays
            return
        if self.housed:  # the app shows it beside her
            self.house_said = (text, None if seconds is None else time.monotonic() + seconds)
            return
        self.label.config(text=text)
        self.bubble_until = None if seconds is None else time.monotonic() + seconds
        if not self.bubble_shown:
            self.bubble_off = None
        if not self.bubble_shown and not self.hidden:
            self.bubble.deiconify()
            self.bubble_shown = True
        self.bubble_pos = None
        self._place_bubble()

    # -- mouse ----------------------------------------------------------------
    def _press(self, e) -> None:
        self._wake(0.5)
        self.grab = (e.x_root, e.y_root, e.x_root - self.x, e.y_root - self.y)
        self.drag_v = (0.0, 0.0)
        self.held_at = (self.x, self.y)
        self.held_moved = False
        self.trail.clear()

    def _drag(self, e) -> None:
        if not self.grab:
            return
        sx, sy, ox, oy = self.grab
        if not self.held_moved and math.hypot(e.x_root - sx, e.y_root - sy) < 5:
            return
        self.held_moved = True
        if self.mode != "held":
            self._wake()
        self.mode = "held"
        self.climb, self.skid_v = None, 0.0
        self.x, self.y = e.x_root - ox, e.y_root - oy
        self.platform = None
        self.trail.append((time.perf_counter(), self.x, self.y))

    def _release(self, e) -> None:
        self.last_touch = time.monotonic()
        spot = self._desk_spot(e.x_root, e.y_root) if self.mode == "held" else None
        if spot is not None and self.go_desk(drop_at=spot):  # dropped onto the desk mascot's screens
            self.grab = None
            self.trail.clear()
            return
        if self.mode == "held":
            vx, vy = self._throw_speed()
            lim = 30 * self.sf
            self.vx = max(-lim, min(lim, vx))
            self.vy = max(-lim, min(lim, vy))
            self.drag_v = (self.vx, self.vy)
            if math.hypot(self.vx, self.vy) > 6 * self.sf:  # a throw, not just being put down
                self.throws = [t for t in self.throws if self.last_touch - t < 40] + [self.last_touch]
            self.mode, self.bounces, self.impact = "air", 0, 0.0
            self.jump_target = None
        elif self.grab and self.astate == "speaking" and "hush" in self.actions:
            self.actions["hush"]()  # a click while it talks: it stops and listens
        elif self.grab:
            self.happy_until = time.monotonic() + 1.5
            self.blush_until = time.monotonic() + 2
            self.affection = min(1.0, self.affection + 0.05)
            self.say(random.choice(["Hi!", "Hehe", "♥", "Need anything?", "That tickles!", "Boop!", "Yes?"]), 2)
            self._hop(6)
        self.grab = None
        self.trail.clear()

    # -- the desk mascot's screens as a little display (deskdisplay.py) --
    def _desk_spot(self, x: float, y: float) -> tuple[float, float] | None:
        """Desk pixels (left screen 0-239, a gap, right 280-519) for a point on the desk display, or None."""
        from .deskdisplay import on_screens
        from .deskshow import GAP, SCREEN

        if self.deskdisplay is None:
            return None
        p = on_screens((int(x), int(y)), self.deskdisplay.area())
        return None if p is None else (p[1] + p[0] * (SCREEN + GAP), float(p[2]))

    def _desk_display(self) -> None:
        """Every few seconds: keep a hidden window over the desk display, so clicks there reach the page or
        Juniper (nothing of Windows shows on it), and move back any window that's wandered onto it."""
        d = self.deskdisplay
        r = d.area() if d is not None else None
        if r is None:
            if self.catcher is not None:
                self.catcher.destroy()
                self.catcher = None
            return
        if self.catcher is None:
            c = self.catcher = tk.Toplevel(self.root)
            c.overrideredirect(True)
            c.attributes("-topmost", True)
            c.configure(bg="black", cursor="arrow")
            c.bind("<ButtonPress-1>", lambda e: self._desk_mouse("down", e))
            c.bind("<B1-Motion>", lambda e: self._desk_mouse("drag", e))
            c.bind("<ButtonRelease-1>", lambda e: self._desk_mouse("up", e))
            c.bind("<Motion>", lambda e: self._desk_mouse("move", e))
            c.bind("<MouseWheel>", lambda e: self.browser.wheel(-e.delta) if self._on_page(e) else None)
            c.bind("<Key>", self._desk_key)
            self.catcher_at = None
        if self.catcher_at != r:
            self.catcher_at = r
            self.catcher.geometry(f"{r[2] - r[0]}x{r[3] - r[1]}+{r[0]}+{r[1]}")
        try:
            d.rescue_windows()
        except Exception:
            log.exception("Desk display: moving a window back")

    def _on_page(self, e) -> tuple[int, int] | None:
        """Where on the page (screen pixels) the pointer is, if a page is on the left screen and it's there."""
        from .deskdisplay import on_screens

        if self.browser is None or self.desk is None or self.desk.showing != "tab":
            return None
        p = on_screens((e.x_root, e.y_root), self.deskdisplay.area())
        return (p[1], p[2]) if p and p[0] == 0 else None

    def _desk_mouse(self, what: str, e) -> None:
        walker = self.desk.walker if self.desk is not None else None
        spot = self._desk_spot(e.x_root, e.y_root)
        if what == "down" and walker is not None and spot is not None and walker.hit(*spot):
            self.desk_drag = True  # picked her up off its screens
            walker.grab(*spot)
            self._wake()
            return
        if self.desk_drag:
            if what == "drag" and spot is not None:
                walker and walker.drag(*spot)
            elif what == "up":
                self.desk_drag = False
                if spot is None and self.at_desk:  # carried back onto the PC screen: she falls from there
                    self.desk.end_visit()
                    self.back_from_desk(1, at=(e.x_root, e.y_root))
                elif walker is not None:
                    walker.drop()
            return
        page = self._on_page(e)
        if page is None:
            return
        if what == "down":
            self.catcher.focus_force()  # you clicked the page: your typing goes to it
        self.browser.mouse({"down": "down", "up": "up"}.get(what, "move"), *page)

    _KEYS = {"Return": "Enter", "BackSpace": "Backspace", "Tab": "Tab", "Escape": "Escape", "Delete": "Delete",
             "Left": "ArrowLeft", "Right": "ArrowRight", "Up": "ArrowUp", "Down": "ArrowDown", "Home": "Home",
             "End": "End", "Prior": "PageUp", "Next": "PageDown", "space": " "}

    def _desk_key(self, e) -> None:
        if self.browser is None or self.desk is None or self.desk.showing != "tab":
            return
        if e.keysym == "Left" and e.state & 0x20000:  # Alt+Left: back
            return self.browser.back()
        if e.keysym in self._KEYS:
            return self.browser.key(self._KEYS[e.keysym])
        if e.char and e.char.isprintable():
            self.browser.text(e.char)

    def _throw_speed(self) -> tuple[float, float]:
        """The mouse's speed over its last tenth of a second (pixels per 1/30 s), or none if it had stopped:
        the throw she gets is the one you made, not a frame-rate average."""
        now = time.perf_counter()
        pts = [p for p in self.trail if now - p[0] < 0.1]
        if len(pts) < 2 or now - pts[-1][0] > 0.06:
            return 0.0, 0.0
        span = pts[-1][0] - pts[0][0]
        if span < 0.008:
            return self.drag_v
        return (pts[-1][1] - pts[0][1]) / span / 30, (pts[-1][2] - pts[0][2]) / span / 30

    # -- main loop -------------------------------------------------------------------------------------
    def _every(self, name: str, seconds: float) -> bool:
        """True about once every `seconds`, however many frames are being drawn."""
        now = time.monotonic()
        if now < self.due.get(name, 0.0):
            return False
        self.due[name] = now + seconds - 0.002
        return True

    def _wake(self, seconds: float = 0.2) -> None:
        """Something happened: draw the next frame now, at full speed."""
        self.lively_until = max(self.lively_until, time.monotonic() + seconds)
        if self.pace <= _REST and self.job_id:
            self.root.after_cancel(self.job_id)
            self.pace, self.next_frame = FPS, time.perf_counter()
            self.job_id = self.root.after(1, self._tick)

    def _pace(self, now: float) -> int:
        """How many frames a second the next moment needs. Breathing is slow enough for 10; walking gets 30;
        jumps, changes of pose, expressions and talking get them all."""
        if self.housed:
            return _MOVE if self.astate != "idle" or self.activity != "idle" or now < self.lively_until else 20
        if self.hidden or self.at_desk:
            return _AWAY
        if self.rig is None:
            return _MOVE
        if self.mode != "ground" or now < self.lively_until or (self.rig.moving and not self.walked):
            return FPS
        if self.walked or self.astate in ("speaking", "acting") or self.rig.playing:
            return _MOVE
        if self.room_view and self.room_view.fading or self.camera and self.camera.visible:
            return _MOVE
        cx, cy = self.prev_cursor  # a cursor nearby may be about to pet or grab it
        if math.hypot(cx - self.x, cy - self.y + self.h / 3) < 160 * self.sf and idle_seconds() < 2:
            return _MOVE
        return _REST

    def _tick(self) -> None:
        start = time.perf_counter()
        gap, self.last_tick = start - self.last_tick, start
        # timers wobble by a millisecond or two: move by even steps unless a frame was really late
        even = 1 / self.pace
        self.dt = even if abs(gap - even) < 0.005 else min(gap, 0.12 if self.mode == "ground" else 0.05)
        self.k = self.dt * 30
        try:
            self._step()
        except Exception:
            log.exception("Mascot step failed")
        self.pace = self._pace(time.monotonic())
        if winmm := getattr(ctypes.windll, "winmm", None):  # 1 ms timers cost power: only for fast movement
            if (self.pace > _REST) != self.sharp_timer:
                self.sharp_timer = not self.sharp_timer
                (winmm.timeBeginPeriod if self.sharp_timer else winmm.timeEndPeriod)(1)
        step = 1 / self.pace
        self.next_frame += step
        now = time.perf_counter()
        if not now - 0.001 < self.next_frame <= now + step:  # late, or the pace changed: carry on from here
            self.next_frame = max(now, start + step)
        since, frames, spent = self.work
        self.work = [since, frames + 1, spent + now - start]
        if now - since > (60 if self.frame_logs < 1 else 3600):  # after a minute, then every hour
            self.frame_logs += 1
            log.info("Animation running: %.1f frames a second on average, %.1f%% of one core",
                     frames / (now - since), 100 * spent / (now - since))
            self.work = [now, 0, 0.0]
        self.job_id = self.root.after(max(1, round((self.next_frame - now) * 1000)), self._tick)

    def _step(self) -> None:
        now = time.monotonic()
        if self.deskdisplay is not None and self._every("deskdisplay", 2):
            self._desk_display()
        if self._every("top", 2):
            self.wa = work_area()
            self.root.attributes("-topmost", True)
            if self.bubble_shown:
                self.bubble.attributes("-topmost", True)
        if self.astate == "listening" and now > self.listen_until:
            self.astate = "idle"  # nobody said anything after "Claude"
        if self.screen and self._every("screen", 0.1):
            self.scr = self.screen.snapshot() if self.watching_var.get() else None
            self._react_to_screen(now)
        cx, cy = cursor()
        if self._every("front", 0.1 if self.platform is None else 0.03):
            self._track_foreground()
        self.walked = 0.0
        if self.mode == "held":  # how fast it's being swung around, for throwing
            keep = 0.6 ** self.k
            self.drag_v = tuple(keep * v + (1 - keep) * (a - b) / self.k
                                for v, a, b in zip(self.drag_v, (self.x, self.y), self.held_at))
            self.held_at = (self.x, self.y)
        if self.at_desk:  # on the desk mascot's screens: nothing moves here until she's back
            pass
        elif self.housed:  # in the app: no walking about, but her moods, poses and talking go on
            if now > self.act_until and self.activity != "idle":
                self._set_activity("idle", 1e9)  # done there: she stays standing beside it
        else:
            if not self.hidden:
                self._alive(now, cx, cy)
            if self.mode in ("ground", "crouch"):
                self._ground(now, cx, cy)
            elif self.mode == "air":
                self._air(now)
            elif self.mode == "wall":
                self._wall(now)
            elif self.mode == "hang":
                self._hang(now)
        self._render(now, cx, cy)
        self._place()
        if self._every("camera", 0.03):
            self._show_camera()
        if self._every("room", 0.06):
            self._show_room(cx, cy)
        if self.bubble_shown and not self.housed:
            if self.bubble_until is not None and now > self.bubble_until:
                self.bubble.withdraw()
                self.bubble_shown = False
            else:
                self._place_bubble()
        if self._every("phone", 0.5):
            s = self.scr
            self.phone_state = {"astate": self.astate, "activity": self.activity, "kind": s.kind if s else "",
                                "app": _app_label(s.app) if s else "", "ready": self.ready}
        self.own_rects = [(int(self.x - self.w / 2), int(self.y - FEET * self.S - self.top_pad),
                           int(self.x + self.w / 2), int(self.y - FEET * self.S - self.top_pad + self.h))]
        if self.bubble_shown and self.bubble_pos:
            bx, by = self.bubble_pos
            self.own_rects.append((bx, by, bx + self.bubble.winfo_width(), by + self.bubble.winfo_height()))

    def _show_room(self, cx: int, cy: int) -> None:
        """Its furniture, on the taskbar in a corner."""
        if self.room is None or self.rig is None:
            return
        if not self.room_var.get() or self.hidden or self.theater or self.housed:
            self.in_room = False
            if self.room_view:
                self.room_view.hide()
            return
        going = self.activity == "walk" and self.after_walk.startswith("use:")
        if self.in_room and not going and self.mode != "held":
            r = self.room_view.rect
            self.in_room = self.platform is None and r[0] - 60 < self.x < r[2] + 60
        if self.in_room or self.room_view and self.room_view.visible:
            self.room_view.update(self.S, self.wa, self.books, bool(self.job), (cx, cy), self.layer.hwnd, self.in_room)

    def _spots(self) -> dict:
        """Where each piece of furniture is (even while the room is hidden), or nothing without a room."""
        if self.room is None or self.rig is None or not self.room_var.get() or self.hidden or self.theater:
            return {}
        if self.room_view is None:
            self.room_view = room.RoomView(self.root, self.room)
            self.own.add(self.room_view.hwnd)
        return self.room_view.spots(self.S, self.wa)

    def approach(self, rect: tuple[int, int, int, int], noticed: float) -> None:
        """A document panel was just put up or turned: stand next to it, once."""
        if noticed == self.presented or self.mode != "ground" or self.platform is not None or self.hidden or self.theater \
                or time.monotonic() - noticed > 8:
            return
        self.presented = noticed
        l, _, r, _ = rect
        gap = self.half + 16 * self.sf
        sides = [x for x in (l - gap, r + gap) if self.wa[0] + self.half <= x <= self.wa[2] - self.half]
        if not sides or l - gap * 1.6 < self.x < r + gap * 1.6 and not l < self.x < r:
            return  # no room beside it, or there already
        self.target_x, self.after_walk, self.trip_at = min(sides, key=lambda x: abs(x - self.x)), "present", 0.0
        self._set_activity("walk", 12)

    def set_job(self, job: str, at: str = "desk") -> None:
        """Real work started or ended in the background: go to the desk (or another piece) for it, or get up."""
        if job != self.job:
            self.job, self.job_at = job, at
            if self.activity in ("desk", "idle", "sit", "rest", "walk", "lookaround"):
                self.act_until = 0.0

    def _visit(self, piece: str, then: str = "") -> bool:
        """Walk to a piece of furniture and use it."""
        spot = self._spots().get(piece)
        if spot is None:
            return False
        if self.platform is not None:
            self.visit_next = piece
            self._drop_down()
            return True
        self.target_x, self.after_walk, self.trip_at = spot[0], f"use:{piece}:{then}", 0.0
        self._set_activity("walk", 30)
        self.in_room = True
        return True

    def _use(self, piece: str, then: str) -> None:
        spot = self._spots().get(piece)
        if spot is None:
            return self._set_activity("idle", 2)
        x, seat, self.facing, act = spot
        self.did[piece] = time.monotonic()
        if self.heart:
            self.heart.went(piece)
        self.x, self.seat = x, (x, seat)
        act = then or ("desk" if piece == "desk" else act)
        self._set_activity("watering" if act == "water" else act,
                           {"rest": random.uniform(20, 60), "sleep": 90, "desk": random.uniform(8, 16), "water": 6.5,
                            "read": random.uniform(10, 20)}.get(act, random.uniform(5, 10)))
        if act == "sleep":
            self.say("z z z", None)

    def _show_camera(self) -> None:
        """The webcam picture in the bottom-left corner, while hand gestures are on."""
        g = self.gestures
        if g is None:
            return
        g.speed = self.hand_speed_var.get()
        on = g.enabled and self.camera_var.get() and not self.hidden
        if not on:
            g.view_width = 0
            if self.camera:
                self.camera.hide()
            return
        if self.camera is None:
            dpi = user32.GetDpiForSystem() if hasattr(user32, "GetDpiForSystem") else 96
            self.camera = camview.CameraView(self.root, round(180 * dpi / 96))
            self.own.add(self.camera.hwnd)
        if not self.camera.safe:
            return
        g.view_width = self.camera.width
        picture, left, bottom = g.picture, self.wa[0] + 12, self.wa[3] - 12
        if picture is None and not self.camera.visible:
            picture = camview.draw(None, None, "starting", self.camera.width)
        if picture is not None and picture is not self.camera_shown:
            self.camera_shown = picture
            self.camera.show(picture, left, bottom)

    # -- being alive: petting, startles, thoughts, noticing you ------------------------------
    def _alive(self, now: float, cx: int, cy: int) -> None:
        px, py = self.prev_cursor
        self.prev_cursor = (cx, cy)
        dx, speed = cx - px, math.hypot(cx - px, cy - py) / self.k
        top = self.y - FEET * self.S
        inside = abs(cx - self.x) < self.w / 2 and top <= cy <= self.y + 2 * self.S
        # petting: rubbing the cursor back and forth over it
        if inside and abs(dx) >= 1 and self.mode == "ground":
            d = _sign(dx)
            if d != self.pet_dir:
                self.pet_dir = d
                self.pet_hits = [t for t in self.pet_hits if now - t < 1.5] + [now]
                if len(self.pet_hits) >= 5 and now > self.pet_react_at:
                    self.pet_hits = []
                    self.pet_react_at = now + 2.5
                    self.last_touch = now
                    self.affection = min(1.0, self.affection + 0.1)
                    self._felt("affection", 0.15, "being petted")
                    self.happy_until, self.blush_until = now + 2.5, now + 4
                    if self.activity in ("sleep", "lie", "sulk"):
                        self._set_activity("idle", 2)
                    if not self.bubble_shown or (self.bubble_until or 0) < now + 1:
                        self.say(persona.pick(persona.PETTED), 1.8)
        # a fast swoosh right past it: startled, hops back
        near = math.hypot(cx - self.x, cy - (top + self.h / 2)) < 140 * self.sf
        if near and not inside and speed > 90 * self.sf and now > self.whoosh_at and self.mode == "ground" \
                and self.astate == "idle":
            self.whoosh_at = now + 12
            self.startle_until = now + 0.7
            self.ignore = None
            self._start_jump(-_sign(cx - self.x) * 3 * self.sf, -6 * self.sf, self.platform)
            if random.random() < 0.5:
                self.say(random.choice(["Whoa!", "Eek!", "Hey, careful!"]), 1.5)
        if not self._every("notice", 0.5):
            return
        # you came back after a while away
        idle = idle_seconds()
        if idle > 300:
            self.away = True
        elif self.away and idle < 3:
            self.away = False
            if self.astate == "idle":
                if self.activity == "sleep":
                    self._set_activity("stretch", 1.4)
                else:
                    self._set_activity("wave", 1.6)
                    self._hop(6)
                line = persona.pick(persona.WELCOME)
                if not self._speak(line):
                    self.say(line, 2.5)
                self.last_touch = now
        # the charger
        if now - self.power_checked > 5:
            self.power_checked = now
            plugged, pct = power()
            if plugged is not None and self.plugged is not None and plugged != self.plugged and self.astate == "idle":
                if plugged:
                    self.cheer_until = now + 2
                    self.say(random.choice(["Ooh, power!", "Mmm, electricity.", "Charging. Nice."]), 2.5)
                    self._hop(6)
                else:
                    self.startle_until = now + 0.6
                    self.say(random.choice(["Hey, who unplugged me?", "On battery now.", "Unplugged! Brave."]), 2.5)
            self.plugged = plugged
            if pct is not None and not plugged and pct <= 15 and pct < self.low_batt_said - 4:
                self.low_batt_said = pct
                self.worried_until = now + 3
                self.say(f"Battery's at {pct} percent. Charger, maybe?", 4)
            elif plugged:
                self.low_batt_said = 101
        # a thought now and then
        if now > self.thought_at and self.astate == "idle" and not self.bubble_shown and self.mode == "ground" \
                and self.activity not in ("sleep", "watch") and not self.away:
            chatty = self.comment_var.get() == "often"
            self.thought_at = now + (random.uniform(50, 130) if chatty else random.uniform(150, 420))
            hour = time.localtime().tm_hour
            bored = self._boredom(now)
            if 1 <= hour < 5 and random.random() < 0.6:
                text = persona.pick(persona.NIGHT).format(t=time.strftime("%I:%M").lstrip("0"))
                self._set_activity("yawn", 1.6)
            elif bored > 0.6 and random.random() < 0.6:
                text = persona.pick(persona.BORED)
                self._set_activity(random.choice(["sigh", "sulk", "lie"]), random.uniform(5, 9))
            else:
                text = persona.pick(persona.MUSINGS)
                if random.random() < 0.5:
                    self._set_activity("daydream", random.uniform(5, 8))
            if not self._speak(text):
                self.say(text, max(3.0, len(text) / 14))

    def _feelings(self) -> None:
        text = self.heart.summary() if self.heart else "Still waking up."
        self.say(text, max(4.0, len(text) / 12))

    def _felt(self, name: str, strength: float, why: str = "") -> None:
        if self.heart:
            self.heart.feel(name, strength, why)

    def _speak(self, text: str) -> bool:
        """Say a thought out loud when it's set to talk often (in the background; False if not now)."""
        if self.comment_var.get() != "often" or "speak" not in self.actions:
            return False
        threading.Thread(target=self.actions["speak"], args=(text,), daemon=True).start()
        return True

    def _boredom(self, now: float) -> float:
        return min(1.0, (now - max(self.last_event, self.last_touch)) / 900)

    def _energy(self) -> float:
        """Lower late at night: more yawns and naps, fewer acrobatics."""
        if self.heart:  # the same energy it talks with (heart.py)
            return min(1.0, self.heart.energy())
        hour = time.localtime().tm_hour
        return 0.3 if 1 <= hour < 6 else 0.6 if hour >= 23 or hour < 1 else 1.0

    def _track_foreground(self) -> None:
        fg = user32.GetForegroundWindow()
        if not fg or fg in self.own or class_name(fg) in _SHELL_CLASSES:
            return
        self.last_fg = fg
        r = window_rect(fg)
        # true full screen (games, F11, video) covers the monitor; a maximized window does too when the
        # taskbar auto-hides, but Windows marks it as zoomed
        full = bool(r) and r[0] <= 0 and r[1] <= 0 and r[2] >= self.screen_wh[0] and r[3] >= self.screen_wh[1] \
            and not user32.IsZoomed(fg)
        theater = full and bool(self.scr) and self.scr.kind == "video"
        if theater != self.theater:
            self.theater = theater
            if theater:  # pop down into the bottom corner and watch along
                self.platform, self.mode, self.vx, self.vy = None, "ground", 0.0, 0.0
                self.climb, self.skid_v = None, 0.0
                self.x = self.screen_wh[0] - 70 * self.sf
                self._set_activity("watch", 1e9)
                self.say(random.choice(["Ooh, what are we watching?", "Movie time!", "Mind if I watch too?"]), 3)
            else:
                self._set_activity("idle", 1)
        hide = full and not theater  # games and other full-screen apps: step aside
        if hide != self.hidden:
            self.hidden = hide
            if hide:
                self.root.withdraw()
                self.bubble.withdraw()
                self.bubble_shown = False
            elif not self.housed and not self.at_desk:
                self.root.deiconify()
                self.placed = None

    # -- what's on screen -------------------------------------------------------------
    def _screen_kind(self) -> str:
        s = self.scr
        if not s or self.hidden:
            return ""
        if s.kind in ("reading", "browsing", "terminal", "chat"):
            return "study" if s.kind != "chat" else "peek"
        return s.kind  # video, music, code, game, other

    def _react_to_screen(self, now: float) -> None:
        s = self.scr
        if not s or self.hidden or self.astate != "idle" or self.mode not in ("ground", "crouch"):
            return
        if s.cut_at > self.seen_cut:
            self.seen_cut = s.cut_at
            if self.activity == "watch":
                self.startle_until = now + 0.5
        if s.mood_at > self.seen_mood:
            self.seen_mood = s.mood_at
            if s.mood == "worried":
                self.worried_until = now + 4
                self.say(persona.pick(persona.TROUBLE).format(text=s.mood_text), 4)
            elif s.mood == "cheer":
                self.cheer_until = now + 2.5
                self.say(persona.pick(persona.CHEER), 2.5)
                self._hop(7)
        if self.activity in ("watch", "study", "groove", "peek") and now > self.react_at:
            self.react_at = now + random.uniform(90, 240)
            if not self.bubble_shown and random.random() < 0.5:
                pool = _REACT["music" if self.activity == "groove" else
                              "code" if s.kind == "code" else
                              "video" if self.activity == "watch" else "study"]
                self.say(random.choice(pool), 2)

    # -- moving around ----------------------------------------------------------------------
    def _platform(self, hwnd):
        """(left, top, right) of a window's top edge we can stand on, or None."""
        r = window_rect(hwnd)
        if not r:
            return None
        left, top, right = max(r[0], self.wa[0]), r[1], min(r[2], self.wa[2])
        if right - left < self.half * 4 or top - FEET * self.S < self.wa[1] or top > self.wa[3] - 20:
            return None
        return left, top, right

    def _visible(self, hwnd, x: float, top: int) -> bool:
        """Is this window's top edge actually on top at x (not covered by another window)?"""
        h = user32.WindowFromPoint(wt.POINT(int(x), int(top + 2 * self.S + 6)))
        return bool(h) and user32.GetAncestor(h, 2) == hwnd

    def _set_activity(self, name: str, seconds: float) -> None:
        self.activity, self.act_until, self.act_start = name, time.monotonic() + seconds, time.monotonic()

    def _ground(self, now: float, cx: int, cy: int) -> None:
        if self.mode == "crouch":  # anticipation before a jump
            if now - self.crouch_t >= 0.13:
                vx, vy, target = self.launch
                self.mode, self.vx, self.vy, self.jump_target = "air", vx, vy, target
                self.platform = None
            return
        if self.theater:
            self.y = self.screen_wh[1]
            self.x = min(self.x, self.screen_wh[0] - self.half)
            if self.astate == "idle" and self.activity != "watch":
                self._set_activity("watch", 1e9)
            return
        if self.platform is not None:
            p = self._platform(self.platform)
            if p is None or not self._visible(self.platform, self.x, p[1]):
                return self._fall()
            if self.plat_prev and p != self.plat_prev:
                self.lively_until = now + 0.3  # the window it's on is being moved
            if self.plat_prev:
                self.x += p[0] - self.plat_prev[0]  # ride along when the window moves
            self.plat_prev = p
            self.y = p[1]
            lo, hi = p[0] + self.half, p[2] - self.half
        else:
            seated = self.activity in ("rest", "sleep") and abs(self.x - self.seat[0]) < 4 and self.astate != "acting"
            if abs((self.seat[1] if seated else 0.0) - self.lift) > 1:
                self.lively_until = now + 0.1
            self.lift += ((self.seat[1] if seated else 0.0) - self.lift) * (1 - math.exp(-12 * self.dt))
            self.y = self.wa[3] - (self.lift if self.lift > 0.5 else 0.0)
            lo, hi = self.wa[0] + self.half, self.wa[2] - self.half
        if self.skid_v and self.mode == "ground":  # sliding to a stop after a throw
            self.x += self.skid_v * self.k
            self.skid_v *= 0.8 ** self.k
            if abs(self.skid_v) < 0.3 * self.sf:
                self.skid_v = 0.0
            if not lo <= self.x <= hi:
                if self.platform is not None:  # off the end of the window she was on
                    v, self.skid_v = self.skid_v, 0.0
                    self._fall()
                    self.vx = v
                    return
                self.skid_v, self.bump_t = 0.0, now
        self.x = min(max(self.x, lo), hi)

        if self.jump_after_action and now > self.jump_after_action:
            self.jump_after_action = 0.0
            if self.last_fg != self.platform and self._jump_to(self.last_fg):
                return
        if self.astate != "idle" and not (self.activity == "walk" and self.after_walk == "present"):
            return
        # cursor comes close: look at it, sometimes wave
        if math.hypot(cx - self.x, cy - (self.y - FEET * self.S / 2)) < 90 * self.sf and now > self.wave_at \
                and self.activity in ("idle", "sit", "watch", "study", "peek"):
            self.wave_at = now + 25
            if random.random() < 0.5:
                self._set_activity("wave", 1.4)
        if self.activity == "bounce" and self.hops_left > 0 and now - self.land_t > 0.12:
            self.hops_left -= 1
            self._hop(5)
            return
        if now >= self.act_until:
            if self.activity == "trip":
                self.say(random.choice(["…I'm okay.", "Meant to do that.", "Nobody saw that."]), 2)
            self._choose(now, lo, hi)
        if self.activity in ("walk", "chase"):
            tx = self.target_x if self.activity == "walk" else min(max(cx, lo), hi)
            tx = min(max(tx, lo), hi)
            d = tx - self.x
            if self.activity == "walk" and self.trip_at and now > self.trip_at:
                self.trip_at = 0.0
                self.after_walk = ""
                self._set_activity("trip", 2.4)
                return
            if abs(d) < 3 * self.sf:
                if self.activity == "walk":
                    nxt, self.after_walk = self.after_walk, ""
                    if nxt.startswith("use:"):
                        self._use(*nxt.split(":")[1:])
                    elif nxt == "present":  # face the page
                        front = self.panels.front if self.panels else None
                        self.facing = _sign(front.centre()[0] - self.x) if front else self.facing
                        self._set_activity("idle", random.uniform(5, 8))
                    elif nxt == "climb":
                        if not self._start_climb("screen"):
                            self._set_activity("idle", 2)
                    elif nxt == "wclimb":
                        hwnd, self.climb_hwnd = self.climb_hwnd, None
                        if not self._start_climb("window", hwnd) and not self._jump_to(hwnd):
                            self._set_activity("idle", 2)
                    elif nxt == "desk":
                        if not self.go_desk():
                            self._set_activity("idle", 2)
                    elif nxt == "edgepeek":
                        self.facing = -1 if self.x - lo < hi - self.x else 1
                        self._set_activity("edgepeek", 3)
                    elif nxt:
                        self._set_activity(nxt, random.uniform(6, 12))
                    else:
                        self._set_activity("idle", random.uniform(1.5, 4))
            else:
                # speeds up, then slows down before it gets there
                speed = 2.2 * self.sf * (1.7 if self.activity == "chase" else 1.0)
                want = _sign(d) * min(speed, max(0.6 * self.sf, abs(d) * 0.12))
                self.walk_v += (want - self.walk_v) * (1 - 0.8 ** self.k)
                self.walked = _sign(self.walk_v) * min(abs(d), abs(self.walk_v) * self.k)
                self.x += self.walked
                self.facing = _sign(d)
        else:
            self.walk_v = 0.0

    def _choose(self, now: float, lo: float, hi: float) -> None:
        if self.activity == "sleep" and self.label.cget("text") == "z z z":
            self.bubble_until = now
        if self.visit_next:
            piece, self.visit_next = self.visit_next, ""
            if self._visit(piece):
                return
        if self.job:  # at the desk, or wherever suits it, for as long as the work really lasts
            if self.platform is None and self.activity == {"desk": "desk", "window": "gaze", "shelf": "read", "chair": "rest"}[self.job_at]:
                self._set_activity(self.activity, 10)
                return
            if self._visit(self.job_at) or self._visit("desk"):
                return
        kind = self._screen_kind()
        fg_ok = self.last_fg and self._platform(self.last_fg)
        # Something to pay attention to? Go to it and settle in.
        focus_act = {"video": "watch", "study": "study", "code": "study", "music": "groove", "peek": "peek"}.get(kind)
        if focus_act and now - self.last_event < 1800:
            on_it = self.platform == self.last_fg
            if not on_it and fg_ok and random.random() < 0.7 and self._jump_to(self.last_fg):
                return
            if random.random() < {"watch": 0.85, "study": 0.6, "groove": 0.7, "peek": 0.45}[focus_act]:
                if focus_act in ("watch", "study") and self.scr and self.scr.focus and on_it:
                    # scoot along the edge towards where the action is, then sit
                    self.target_x = min(max(self.scr.focus[0] + random.uniform(-80, 80) * self.sf, lo), hi)
                    if abs(self.target_x - self.x) > 60 * self.sf and random.random() < 0.3:
                        self._set_activity("walk", 6)
                        return
                self._set_activity(focus_act, random.uniform(8, 20))
                return
        energy, bored = self._energy(), self._boredom(now)
        if now - self.last_event > 150 / energy and random.random() < 0.5 * (1.4 - energy):
            if self.activity != "yawn" and random.random() < 0.6:
                self._set_activity("yawn", 1.6)
                return
            if self.platform is None and self._visit("chair", "sleep"):
                return
            self._set_activity("sleep", 90)
            self.say("z z z", None)
            return
        options = {"idle": 3, "walk": 3, "sit": 1.2, "chase": 0.8, "lookaround": 2.2, "tap": 1, "stretch": 0.6,
                   "hum": 1.0, "bounce": 0.9 * energy, "spin": 0.5 * energy, "sneeze": 0.15,
                   "exercise": 0.3 * energy, "daydream": 0.6, "dangle": 1.2, "lie": 0.2 + 0.8 * bored,
                   "sigh": 0.8 * bored, "sulk": 0.4 * bored, "celebrate": 0.15 * energy,
                   "yawn": 0.2 + (1 - energy), "express": 2.5 if self.library else 0}
        hour = time.localtime().tm_hour
        for act, w in {"chai": 1.2 if 6 <= hour < 11 or 16 <= hour < 19 else 0.5, "icecream": 0.5,
                       "balloon": 0.5 * energy, "bubbles": 0.6, "yoyo": 0.6 * energy, "cricket": 0.7 * energy,
                       "plane": 0.5, "kite": 0.5 * energy, "watering": 0.4, "guitar": 0.6, "camera": 0.35,
                       "umbrella": 0.3}.items():
            options[act] = w
        if pieces := [p for p in (self.room.pieces if self._spots() else []) if p != "desk"]:  # the desk is for real work
            # its own corner is where it lives when there's nothing to look at; the chair more as it gets late,
            # the plant only when it could be thirsty
            weigh = {p: 3 * (1.6 - energy) if p == "chair" else 0.0 if p == "lamp" or
                     p == "plant" and now - self.did.get(p, -1e9) < 5400 else 1.0 for p in pieces}
            weigh = {p: w * (0.15 if now - self.did.get(p, -1e9) < 240 else 1) for p, w in weigh.items()}
            if self.in_room:
                options = {k: w * (1 if k in _CALM else 0.04) for k, w in options.items()}
            options["room"] = 5 if any(weigh.values()) else 0
        if self.heart:  # what it feels and is fond of tips the balance, it doesn't decide
            lean = self.heart.leaning()
            options = {k: w * lean.get(k, 1.0) for k, w in options.items()}
            if options.get("room"):
                weigh = {p: w * lean.get(p, 1.0) for p, w in weigh.items()}
        cx, cy = cursor()
        if math.hypot(cx - self.x, cy - self.y) < 260 * self.sf:
            options["peekaboo"] = 0.6
        if self.platform is not None:
            options["edgepeek"] = 0.6
        if fg_ok and self.last_fg != self.platform:
            options["window"] = 2
        if self.platform is not None:
            options["down"] = 1.2
        if self.platform is None and not self.in_room and not self.theater and self.lift < 0.5:
            options["climb"] = 0.5 * energy  # up the side of the screen
            if self.desk is not None and self.desk.linked and not self.desk.busy \
                    and now - self.did.get("desk", -1e9) > 600:
                options["desk"] = 0.35 * energy  # off the side of the screen and into the desk mascot
            r = window_rect(self.last_fg) if fg_ok and self.last_fg != self.platform else None
            if r and r[3] >= self.wa[3] - 30 * self.sf:  # a window that comes down to the taskbar: up its side
                options["wclimb"] = 1.0 * energy
        for act in self.recent_acts:  # not the same things over and over
            if act in options and act not in ("idle", "room"):
                options[act] *= 0.25
        choice = random.choices(list(options), weights=list(options.values()))[0]
        self.recent_acts.append(choice)
        if choice == "window" and self._jump_to(self.last_fg):
            return
        if choice == "down":
            self._drop_down()
            return
        if choice == "room":
            if self._visit(random.choices(list(weigh), list(weigh.values()))[0]):
                return
        if choice == "wclimb":
            r = window_rect(self.last_fg)
            feet = [x for x in ((r[0] - self.half) if r else None, (r[2] + self.half) if r else None)
                    if x is not None and lo <= x <= hi]
            if feet:
                self.target_x, self.after_walk, self.trip_at = min(feet, key=lambda x: abs(x - self.x)), "wclimb", 0.0
                self.climb_hwnd = self.last_fg
                choice = "walk"
            elif self._jump_to(self.last_fg):
                return
        if choice == "desk":  # walk to the side the desk mascot is on and hop off it
            self.target_x, self.after_walk, self.trip_at = (lo if self.desk_side() < 0 else hi), "desk", 0.0
            choice = "walk"
        if choice == "climb":  # walk to the nearer side first
            self.target_x, self.after_walk, self.trip_at = (lo if self.x - lo < hi - self.x else hi), "climb", 0.0
            choice = "walk"
        if choice in ("window", "down", "room", "wclimb"):
            choice = "idle"
        if choice == "walk":
            self.target_x = random.uniform(lo, hi)
            if random.random() < 0.06 and abs(self.target_x - self.x) > 80 * self.sf:
                self.trip_at = now + random.uniform(0.4, 1.2)  # whoops
        if choice == "edgepeek":  # walk to the edge first, then peer over it
            self.target_x = lo if self.x - lo < hi - self.x else hi
            self.after_walk = "edgepeek"
            choice = "walk"
        if choice == "express":
            self.idle_expression = random.choice(self.library.for_idle())
            self._set_activity("express", self.library.get(self.idle_expression)["duration"])
            return
        if choice == "bounce":
            self.hops_left = 3
        if choice in ("hum", "sneeze", "exercise", "spin", "celebrate", "sigh", "sulk") and not self.bubble_shown:
            line = {"hum": "♪ hm hm hmm ♪", "sneeze": "Ah… ah…", "exercise": "One… two… three…",
                    "spin": "Spin!", "celebrate": "Woo!", "sigh": "*sigh*", "sulk": "Hmph."}[choice]
            if choice in ("hum", "sneeze", "exercise", "sigh") or random.random() < 0.5:
                self.say(line, 2)
        self._set_activity(choice, {"idle": random.uniform(2, 5), "walk": 8, "sit": random.uniform(4, 9),
                                    "chase": 4, "lookaround": 2.4, "tap": 2, "stretch": 1.4, "yawn": 1.6,
                                    "hum": 5, "bounce": 2.5, "spin": 1.4, "sneeze": 2.0, "exercise": 4.2,
                                    "daydream": random.uniform(6, 10), "dangle": random.uniform(8, 16),
                                    "lie": random.uniform(6, 14), "sigh": 2.5, "sulk": random.uniform(4, 7),
                                    "celebrate": 2, "peekaboo": 2.4, "chai": random.uniform(8, 14),
                                    "icecream": random.uniform(6, 10), "balloon": random.uniform(6, 10),
                                    "bubbles": random.uniform(5, 8), "yoyo": random.uniform(4, 7),
                                    "cricket": random.uniform(5, 8), "plane": 1.6, "kite": random.uniform(7, 12),
                                    "watering": 6.5, "guitar": random.uniform(6, 10), "camera": 3,
                                    "umbrella": random.uniform(5, 8), "express": 5.0}[choice])

    def dodge(self) -> None:
        """A little hop away from the cursor (the goodbye). Only a hop: the window and the menu stay where they are."""
        if self.mode == "ground":
            cx, _ = self.prev_cursor
            away = -1 if cx > self.x else 1
            if not self.wa[0] + 80 * self.sf < self.x + away * 120 * self.sf < self.wa[2] - 80 * self.sf:
                away = -away
            self._start_jump(away * 5 * self.sf, -8 * self.sf, None)

    def _start_jump(self, vx: float, vy: float, target) -> None:
        if self.mode == "ground":
            self.mode, self.crouch_t, self.launch = "crouch", time.monotonic(), (vx, vy, target)
            self.ignore = None if target is not None else self.platform
        else:
            self.mode, self.vx, self.vy, self.jump_target = "air", vx, vy, target
        self.facing = _sign(vx) or self.facing

    def _drop_down(self) -> None:
        self.ignore = self.platform
        self._start_jump(random.choice((-1, 1)) * 4 * self.sf, -7 * self.sf, None)
        self.ignore = self.platform

    def _jump_to(self, hwnd, near: float | None = None) -> bool:
        p = self._platform(hwnd)
        if p is None or self.mode not in ("ground", "air"):
            return False
        lo, hi = p[0] + self.half * 1.5, p[2] - self.half * 1.5
        spots = [min(max(near + random.uniform(-40, 40), lo), hi) if near is not None else random.uniform(lo, hi)
                 for _ in range(8)]
        spots = [x for x in spots if self._visible(hwnd, x, p[1])]
        if not spots:
            return False
        tx, ty = spots[0], p[1]
        apex = min(self.y, ty) - 70 * self.sf
        vy0 = -math.sqrt(2 * self.g * (self.y - apex))
        t = -vy0 / self.g + math.sqrt(2 * (ty - apex) / self.g)
        self.ignore = None
        self._start_jump((tx - self.x) / t, vy0, hwnd)
        return True

    def _hop(self, strength: float) -> None:
        if self.mode == "ground":
            self.ignore = None
            self._start_jump(0.0, -strength * self.sf, self.platform)

    def _fall(self) -> None:
        self.mode, self.vx, self.vy = "air", 0.0, 0.0
        self.ignore, self.platform = self.platform, None

    def _air(self, now: float) -> None:
        prev = self.y
        k = self.k
        self.vx *= 0.992 ** k  # a little air resistance: long throws curve down instead of floating
        self.x += self.vx * k
        self.y += self.vy * k + self.g * k * k / 2  # exact, so a jump lands the same at any frame rate
        self.vy = min(self.vy + self.g * k, 28 * self.sf)  # falling speed tops out
        if self.x < self.wa[0] + self.half or self.x > self.wa[2] - self.half:
            self._hit_wall(-1 if self.x < self.wa[0] + self.half else 1, now)
            if self.mode != "air":
                return
        if self.vy < 0 and self.y < self._head_y():  # head against the top of the screen
            self.y = self._head_y()
            if -self.vy > 9 * self.sf:
                self.bonk_t, self.impact = now, max(self.impact, -self.vy)
                self._wake(0.6)
            self.vy = -self.vy * 0.3
        if self.vy > 0:
            for hwnd in {self.jump_target, self.last_fg} - {None, self.ignore}:
                p = self._platform(hwnd)
                if (p and prev <= p[1] <= self.y and p[0] + self.half * 0.5 <= self.x <= p[2] - self.half * 0.5
                        and self._visible(hwnd, self.x, p[1])):
                    return self._land(hwnd, p, now)
            if self.y >= self.wa[3]:
                return self._land(None, None, now)
        if self.y > self.screen_wh[1] + 200:  # fell off somewhere strange: respawn
            self.x, self.y = float(self.wa[2] - 160 * self.sf), float(self.wa[1])

    # -- the screen's edges ------------------------------------------------------------------------
    def _head_y(self) -> float:
        """Feet line when her head touches the top of the screen."""
        return self.wa[1] + 9.5 * self.S

    def _hang_y(self) -> float:
        """Feet line when her raised hands hold the top of the screen."""
        return self.wa[1] + 13 * self.S

    def _hit_wall(self, side: int, now: float) -> None:
        """She reaches the left (-1) or right (1) side of the screen in the air: a hard throw splats her
        against it (she clings, slides a little, pushes off); anything softer bounces off."""
        self.x = self.wa[0] + self.half if side < 0 else self.wa[2] - self.half
        speed = abs(self.vx)
        if speed > 11 * self.sf and self.y < self.wa[3] - 6 * self.S and not self.theater:
            self.mode, self.wall_side, self.wall_until, self.climb = "wall", side, now + 0.7, None
            self.impact = max(self.impact, speed)
            self.vx, self.vy = 0.0, min(self.vy, 0.0) * 0.2
            self.bump_t = now
            self.jump_target = None
            self._wake(1)
            return
        if speed > 4 * self.sf:
            self.bump_t = now
        self.vx = -self.vx * 0.45

    def _leap(self, direction: int) -> None:
        """Push off a side edge (or let go of the top) into the air."""
        self.mode, self.climb = "air", None
        self.vx, self.vy = direction * random.uniform(2.5, 4.5) * self.sf, -random.uniform(3, 6) * self.sf
        self.bounces, self.impact, self.jump_target, self.ignore = 0, 0.0, None, None
        self.facing = direction or self.facing

    def _let_go(self, vx: float = 0.0) -> None:
        self.mode, self.climb, self.vx, self.vy = "air", None, vx, 0.0
        self.bounces, self.impact, self.jump_target, self.ignore = 0, 0.0, None, None

    def _wall(self, now: float) -> None:
        """On a side edge: splatted there, or climbing it on purpose (the screen's side, or a window's)."""
        c = self.climb
        self.facing = self.wall_side
        if c is None:  # splatted: peel off slowly, then push away
            self.x = self.wa[0] + self.half if self.wall_side < 0 else self.wa[2] - self.half
            if now < self.wall_until:
                self.y = min(self.wa[3], self.y + 0.4 * self.sf * self.k)
            else:
                self._leap(-self.wall_side)
            return
        if self.astate != "idle":  # she's needed: down she comes
            return self._leap(-self.wall_side)
        if c["kind"] == "window":  # the window must still be there, unmoved, for her to hold on to
            r = window_rect(c["hwnd"])
            if not r or not user32.IsWindowVisible(c["hwnd"]) or user32.IsIconic(c["hwnd"]) \
                    or abs((r[0] if self.wall_side > 0 else r[2]) - c["edge"]) > 3:
                return self._let_go()
            c["to"] = r[1]
            self.x = c["edge"] - self.wall_side * self.half
        else:
            self.x = self.wa[0] + self.half if self.wall_side < 0 else self.wa[2] - self.half
        top = self._hang_y() if c["top"] else c["to"]
        if self.y > top + 0.5:
            self.walked = min(self.y - top, 4 * self.sf * self.k)
            self.y -= self.walked
            return
        if c["kind"] == "window":  # over the top and onto it
            p = self._platform(c["hwnd"])
            step = self.x + self.wall_side * self.half * 2.2
            if p is None or not self._visible(c["hwnd"], step, p[1]):
                return self._leap(-self.wall_side)
            self.x, self.y = step, float(p[1])
            self.mode, self.platform, self.plat_prev, self.climb = "ground", c["hwnd"], p, None
            self.land_t = now
            self._set_activity("lookaround", 2.4)
            return
        if c["top"]:  # at the top of the screen: hold on and go along it hand over hand
            self.mode, self.hang_until = "hang", now + random.uniform(2.5, 5)
            self.facing = -self.wall_side
            return
        if not self.wall_until:
            self.wall_until = now + random.uniform(0.8, 2)  # a look round from up here
        elif now > self.wall_until:
            self._leap(-self.wall_side)

    def _hang(self, now: float) -> None:
        self.y = self._hang_y()
        step = self.facing * 0.9 * self.sf * self.k
        lo, hi = self.wa[0] + self.half, self.wa[2] - self.half
        if not lo <= self.x + step <= hi:
            self.facing = -self.facing
        else:
            self.x += step
            self.walked = step
        if now > self.hang_until or self.astate != "idle":
            self._let_go(self.facing * 0.5 * self.sf)

    def _start_climb(self, kind: str, hwnd=None) -> bool:
        """At the foot of an edge: up she goes. A window's side only while it's still there and in front."""
        side = -1 if self.x - self.wa[0] < self.wa[2] - self.x else 1
        c = {"kind": kind, "top": False, "to": 0.0, "hwnd": hwnd, "edge": 0.0}
        if kind == "window":
            r = window_rect(hwnd)
            if not r or self._platform(hwnd) is None or hwnd != self.last_fg:
                return False
            if abs(self.x - (r[0] - self.half)) < abs(self.x - (r[2] + self.half)):
                side, c["edge"] = 1, r[0]  # its left side: she's to the left of it, the edge on her right
            else:
                side, c["edge"] = -1, r[2]
            c["to"] = r[1]
        else:
            room = self.wa[3] - self._hang_y()
            c["top"] = random.random() < 0.4 and room > 20 * self.S
            c["to"] = self.wa[3] - random.uniform(0.25, 0.55) * max(0.0, room)
        self.mode, self.wall_side, self.wall_until, self.climb = "wall", side, 0.0, c
        self.platform, self.skid_v = None, 0.0
        self._set_activity("climb", 120)  # (what the phone and the room see; the wall itself decides when it ends)
        self._wake(1)
        return True

    def _land(self, hwnd, p, now: float) -> None:
        self.impact = max(self.impact, self.vy)
        if self.vy > 9 * self.sf and self.bounces < 2 and self.activity != "bounce" and not self.theater:
            self.bounces += 1  # a hard landing bounces a little before she settles
            self.y = p[1] if p else self.wa[3]
            self.vy = -self.vy * (0.32 if self.bounces == 1 else 0.2)
            self.vx *= 0.7
            self.jump_target, self.ignore = hwnd, None  # come down on the same thing again
            self.land_t = now
            return
        hard = self.impact > 14 * self.sf or now - self.bonk_t < 1.5
        self.skid_v = self.vx * 0.8 if abs(self.vx) > 1.5 * self.sf else 0.0  # carried on along the floor
        self.mode, self.vx, self.vy = "ground", 0.0, 0.0
        self.platform, self.plat_prev = hwnd, p
        self.y = p[1] if p else self.wa[3]
        self.jump_target = self.ignore = None
        self.land_t = now
        if hard:
            self.startle_until = now + 0.6
        if self.activity == "bounce" and self.hops_left > 0:
            return
        thrown = [t for t in self.throws if now - t < 5]  # a stop on a wall makes a throw take longer
        if thrown and (hard or abs(self.drag_v[0]) > 12 * self.sf):
            self.throws = [t for t in self.throws if now - t < 40]
            if len(self.throws) >= 3:
                self.throws = []
                self.annoyed_until = now + 4
                self._set_activity("sulk", 4)
                self.say(persona.pick(persona.ANNOYED), 2.5)
            else:
                self.dizzy_until = now + 2.2
                self._set_activity("dizzy", 2.2)
                self.say(persona.pick(persona.THROWN), 2)
            return
        self._set_activity("idle", random.uniform(0.8, 2))
        if self.after_land:
            name, self.after_land = self.after_land, ""
            self.trick(name)

    # -- drawing -----------------------------------------------------------------
    def _gaze(self, now: float, cx: int, cy: int) -> tuple[int, int]:
        """Where the eyes point: the action on screen, the cursor, or a glance around."""
        target = None
        s = self.scr
        if self.panels and self.astate in ("speaking", "acting") and (spot := self.panels.attention()):
            target = spot  # the page it's showing you
        elif self.activity in ("watch", "study", "peek") and s and s.focus:
            target = s.focus
        elif self.activity in ("watch", "study", "peek") and s and s.rect:
            r = s.rect
            target = ((r[0] + r[2]) // 2, (r[1] + r[3]) // 2)
        elif self.panels and (spot := self.panels.attention()):
            target = spot  # the page it's showing you
        elif math.hypot(cx - self.x, cy - self.y) < 400 * self.sf:
            target = (cx, cy)
        if target is None:
            if now > self.glance_until:
                self.glance_until = now + random.uniform(1.5, 4)
                self.look, self.look_y = random.choice([(0, 0), (0, 0), (-1, 0), (1, 0), (0, -1)])
            return self.look, self.look_y
        dx, dy = target[0] - self.x, target[1] - (self.y - FEET * self.S * 0.6)
        look = _sign(dx) if abs(dx) > 30 * self.sf else 0
        look_y = 1 if dy > 40 * self.sf else -1 if dy < -60 * self.sf else 0
        return look, look_y

    def _render(self, now: float, cx: int, cy: int) -> None:
        f = dict(eyes="open", look=0, mouth="", arms="out", legs="stand", bob=0, body="normal", look_y=0,
                 prop="", pframe=0)
        at = now - self.act_start
        breathe = int((now % 3.2) > 1.6)  # slow breathing
        if self.rig is not None:
            breathe = 0.5 - 0.5 * math.cos(now * 2 * math.pi / 3.2)
        f["look"], f["look_y"] = self._gaze(now, cx, cy)
        if self.mode == "held":
            f.update(eyes="wide", arms=("up", "shrug")[int(now * 6) % 2], legs=("dangle", "jump")[int(now * 4) % 2],
                     look=0, mouth="open" if abs(self.drag_v[0]) > 8 else "small")
        elif self.mode == "crouch":
            f.update(body="squash", arms="down", legs="stand", bob=1, look=self.facing if self.vx else f["look"])
        elif self.mode == "air":
            if self.vy < -2 * self.sf:
                f.update(body="tall", arms="up", legs="jump", look=_sign(self.vx) or f["look"])
            else:
                f.update(arms="up" if self.vy < 6 * self.sf else "shrug", legs="dangle", look=_sign(self.vx) or f["look"])
            if self.vy > 18 * self.sf:
                f.update(eyes="wide", mouth="open")
        elif self.mode == "wall":
            f.update(look=self.wall_side, look_y=0)
            if self.climb is None:  # splat
                on = now - self.bump_t
                f.update(body="squash" if on < 0.25 else "normal", arms="up", legs="dangle",
                         eyes="x" if on < 0.45 else "wide", mouth="wobble")
            elif self.walked:  # hand over hand up the edge
                beat = int(now * 5) % 2
                f.update(arms=("flail1", "flail2")[beat], legs=("walk1", "walk2")[beat], body="tall", mouth="small")
            else:  # holding on, having a look round
                f.update(arms="wave", legs="dangle", look=-self.wall_side, mouth="smile", bob=breathe)
        elif self.mode == "hang":
            f.update(arms="up", body="tall", look=self.facing, look_y=0, mouth="grin",
                     legs="jump" if self.walked and int(now * 4) % 2 == 0 else "dangle",
                     eyes="wide" if now > self.hang_until - 0.6 else "happy")
        elif now - self.land_t < 0.14:
            f.update(body="squash", arms="out", bob=1)
        elif self.skid_v:  # sliding along the floor
            f.update(arms="out", legs="stand", eyes="wide", mouth="small", look=_sign(self.skid_v))
        elif self.astate == "listening":
            # attentive: eyes on you, head tipped to one side, a small nod now and then
            f.update(eyes="wide", look=0, look_y=1 if now % 5 < .35 else 0, arms="down", bob=breathe,
                     tilt=.11 if int(now / 5) % 2 else -.11)
        elif self.astate == "thinking":
            f["bob"] = breathe
            for_s = now - self.think_at  # it takes a closer look when the answer takes a while
            self._layer(f, expressions.BUILTIN["analysing" if for_s > 4.8 else "thinking"],
                        for_s - 4.8 if for_s > 4.8 else for_s, now)
        elif self.astate == "speaking":
            loud = self.loudness()
            if loud is not None:  # the mouth follows the sound of its voice
                if now > self.mouth_at:
                    mouth = "open" if loud > .42 else "small" if loud > .1 else ""
                    if mouth != self.mouth:
                        self.mouth, self.mouth_at = mouth, now + 0.06
            elif now > self.mouth_at:
                self.mouth_at = now + random.uniform(0.07, 0.16)
                self.mouth = random.choice(["open", "open", "small", "small", ""])
            gest = int(now / 1.4) % 5
            if self.panels and self.look and self.panels.attention():
                gest = 4  # it points at the page
            f.update(mouth=self.mouth, arms=("out", "wave", "out", "shrug", "point")[gest] if gest != 4 or self.look else "out",
                     look=f["look"] if gest == 4 else 0, look_y=0, bob=breathe)
        elif self.astate == "acting":
            step = int(now * 8) % 4
            f.update(arms=("up", "wave2")[int(now * 4) % 2], legs=("walk1", "stand", "walk2", "stand")[step], bob=step % 2,
                     mouth="smile")
        elif self.activity in ("walk", "chase"):
            step = int(now * (10 if self.activity == "chase" else 8)) % 4
            f.update(legs=("walk1", "stand", "walk2", "stand")[step], arms=("swing1", "out", "swing2", "out")[step],
                     bob=step % 2, look=self.facing, look_y=0)
            if self.rig is not None:  # the rig walks by itself
                f.update(legs="stand", arms="out", bob=0)
        elif self.activity == "desk":  # at its screen, typing
            f.update(eyes="half" if (now % 9) < 2 else "open", look=1, look_y=-1 if (now % 9) < 6 else 0, bob=breathe,
                     arms=("out", "point")[int(now * 5) % 2] if (now % 6) < 4 else "down")
        elif self.activity == "rest":
            f.update(legs="sit", arms="down", bob=breathe, eyes="half" if (now % 14) < 5 else "open",
                     mouth="smile" if (now % 20) < 4 else "")
        elif self.activity == "read":
            f.update(bob=breathe, prop="book", pframe=int(now / 3) % 2, look=0, look_y=1)
        elif self.activity == "gaze":
            f.update(look=self.facing, look_y=-1, arms="down", bob=breathe, eyes="open")
        elif self.activity == "inspect":
            f.update(look=self.facing, look_y=0, prop="magnifier", pframe=int(now / 2) % 2, bob=breathe, eyes="open")
        elif self.activity == "sit":
            f.update(legs="sit", arms="down", bob=breathe)
        elif self.activity == "sleep":
            f.update(legs="sit", arms="down", eyes="closed", bob=breathe, look=0, look_y=1, prop="nightcap")
        elif self.activity == "yawn":
            f.update(legs="stand", arms="up" if at < 1.0 else "out", eyes="closed", mouth="open", body="tall" if at < 1.0 else "normal")
        elif self.activity == "stretch":
            f.update(arms="up", body="tall" if 0.2 < at < 1.1 else "normal", eyes="closed" if at < 1.1 else "open", look=0)
        elif self.activity == "lookaround":
            f.update(look=(-1, -1, 0, 1, 1, 0)[min(int(at * 2.5), 5)], look_y=0)
        elif self.activity == "tap":
            f.update(legs=("tap", "stand")[int(now * 6) % 2], arms="down", bob=breathe)
        elif self.activity == "wave":
            f.update(arms=("wave", "wave2")[int(now * 6) % 2], mouth="smile", eyes="happy")
        elif self.activity == "dance":
            beat = int(at * 4)
            f.update(arms=("up", "swing1", "wave2", "swing2", "shrug", "wave")[beat % 6],
                     legs=("walk1", "jump", "walk2", "tap")[beat % 4], bob=beat % 2, look=(-1, 1)[beat // 2 % 2],
                     mouth="smile", eyes="happy" if beat % 8 > 5 else "open")
            if beat % 8 == 7 and self.mode == "ground" and at % 0.25 < self.dt:
                self._hop(5)
        elif self.activity == "watch":
            f.update(legs="sit", arms="down", bob=breathe)
            if int(now / 25) % 3 != 2:  # a bucket of popcorn, most of the time
                f.update(arms="out", prop="popcorn", pframe=int(now * 1.5) % 2)
            if int(now / 6) % 7 == 3 and (now % 6) < 1.2:
                f.update(mouth="small", bob=int(now * 6) % 2)  # munching popcorn
        elif self.activity == "study":
            f.update(legs="sit", arms="out", bob=breathe, eyes="half" if (now % 11) < 2.5 else "open",
                     prop=("book", "book", "magnifier", "")[int(now / 30) % 4], pframe=int(now / 3) % 2)
            if (now % 7) < 0.6:  # slow nod
                f.update(bob=1, look_y=1)
        elif self.activity == "groove":
            beat = int(now * 4)  # ~120 bpm
            f.update(prop="headphones", pframe=beat // 2 % 2)
            f.update(legs=("tap", "stand")[beat % 2], arms=("swing1", "swing2")[beat // 2 % 2], bob=beat % 2,
                     look=(-1, 1)[beat // 4 % 2], look_y=0, mouth="smile" if beat % 16 > 11 else "",
                     eyes="closed" if beat % 16 in (6, 7) else "open")
        elif self.activity == "peek":
            f.update(legs=("tap", "stand")[int(now * 3) % 2] if (now % 8) < 2 else "stand", arms="down", bob=breathe)
        elif self.activity in _IDLE_ACTS:
            self._pose(f, now, at, breathe)
        else:  # idle, with little fidgets
            f.update(bob=breathe)
            if now > self.fidget_at:
                self.fidget = random.choice(["", "", "", "smile", "lookup", "tapfoot", "armsdown", "shrug", "sway",
                                             "blink2", "hips"])
                self.fidget_until = now + random.uniform(0.6, 1.6)
                self.fidget_at = self.fidget_until + random.uniform(1.5, 4.5)
            if now < self.fidget_until:
                fd = self.fidget
                if fd == "smile":
                    f.update(mouth="smile")
                elif fd == "lookup":
                    f.update(look_y=-1)
                elif fd == "tapfoot":
                    f.update(legs=("tap", "stand")[int(now * 6) % 2])
                elif fd == "armsdown":
                    f.update(arms="down")
                elif fd == "shrug":
                    f.update(arms="shrug", mouth="small")
                elif fd == "sway":
                    f.update(look=(-1, 1)[int(now * 2) % 2], arms=("swing1", "swing2")[int(now * 2) % 2])
                elif fd == "blink2":
                    f.update(eyes="closed" if (now * 6) % 2 < 1 else "open")
                elif fd == "hips":
                    f.update(arms="hips")

        # Claude's mood while talking (and a few seconds after)
        if now < self.emotion_until and self.emotion != "neutral" and self.mode == "ground" \
                and self.astate in ("speaking", "idle"):
            if (spec := expressions.BUILTIN.get(self.emotion)):
                self._layer(f, spec, now - self.emotion_at, now, keep_mouth=self.astate == "speaking")
            else:
                self._mood_face(f, now, talking=self.astate == "speaking")
        if now < self.expression_until and self.mode == "ground":
            self._layer(f, self.expression, now - self.expression_at, now, keep_mouth=self.astate == "speaking")
        # expressions on top of the pose
        if self.mode in ("ground",) and self.astate == "idle":
            if now < self.worried_until:
                f.update(eyes="wide", mouth="small", arms="shrug")
            elif now < self.cheer_until:
                f.update(eyes="happy", mouth="smile", arms=("up", "wave2")[int(now * 6) % 2])
            elif now < self.startle_until:
                f.update(eyes="wide", mouth="small")
        if now - self.bump_t < 0.3 and self.mode != "wall":  # ow, the edge
            f.update(eyes="closed", mouth="wobble")
        if now - self.bonk_t < 0.5:  # ow, the top
            f.update(eyes="x", mouth="open")
        if f["eyes"] in ("open", "half"):
            if now > self.blink_at:
                self.blink_until, self.blink_at = now + 0.12, now + random.uniform(2.5, 6)
                if random.random() < 0.15:  # double blink
                    self.blink_at = now + 0.35
            if now < self.blink_until:
                f["eyes"] = "closed"
        if now < self.happy_until and self.mode != "held":
            f.update(eyes="happy", mouth="smile")
        if now < self.dizzy_until and self.mode == "ground":
            f.update(eyes="x", mouth="wobble", look=(-1, 0, 1, 0)[int(now * 6) % 4])
        elif now < self.annoyed_until and self.mode == "ground" and self.astate == "idle":
            f.update(eyes="angry", arms="hips", mouth="frown")
        f["blush"] = now < self.blush_until
        if f["legs"] == "sit" and f["body"] == "squash":
            f["body"] = "normal"

        if self.stick is not None:
            self._render_sticker(f, now)
            return
        if now < self.idea_until and not f["prop"]:  # the moment it knows what to say
            f.update(prop="bulb", pframe=int(now * 5) % 2)
        if self.rig is not None:
            self.prop_room = _PROP_ROOM.get(f["prop"], 0)
            self.shown_key = (f["eyes"], f["look"], f["mouth"], f["arms"], f["legs"])
            jog = self.mode == "ground" and self.astate == "acting"  # busy: jogging on the spot
            if jog:
                f.update(legs="stand", bob=0)
            speed = self.drag_v[0] if self.mode == "held" else self.vx if self.mode == "air" else \
                -self.skid_v * 0.6 if self.mode == "ground" else 0.0
            lean = max(-0.25, min(0.25, speed * 0.018 / self.sf)) + f.get("tilt", 0.0)
            stepping = bool(self.walked) and self.mode in ("ground", "hang")  # climbing has its own arms and legs
            if stepping:
                lean += self.walked / self.k * 0.03 / self.sf
            if self.mode == "wall":
                lean += self.wall_side * 0.1  # leaning into the edge
            self.rig.update(f, self.dt, 7 * self.dt if jog else self.walked / self.S if stepping else 0.0,
                            jog or stepping, lean)
            return
        key = (f["eyes"], f["look"], f["mouth"], f["arms"], f["legs"], f["bob"], f["body"], f["look_y"],
               f.get("blush", False), f["prop"], f["pframe"])
        self.prop_room = _PROP_ROOM.get(f["prop"], 0)
        if key == self.shown_key:
            return
        img = self.cache.get(key)
        if img is None:
            if config.PIXEL_BITS == "64":  # smooth, softly lit 3D-toy look
                img = self.cache[key] = ImageTk.PhotoImage(_pixel32.render64(build_frame(*key), self.S, KEY))
            elif config.PIXEL_BITS == "32":  # finer pixels, shading, outline
                img = self.cache[key] = ImageTk.PhotoImage(_pixel32.render(build_frame(*key), self.S, KEY))
            else:  # the flat 8-bit original
                base = tk.PhotoImage(width=SW, height=SH)
                for y, row in enumerate(build_frame(*key)):
                    base.put("{" + " ".join(c or KEY for c in row) + "}", to=(0, y))
                img = self.cache[key] = base.zoom(self.S)
        self.canvas.itemconfig(self.sprite, image=img)
        self.shown_key = key

    _MOOD_POSE = {"neutral": "normal", "happy": "happy", "excited": "excited", "playful": "pointing",
                  "calm": "normal", "sad": "sad", "sympathetic": "sad", "serious": "determined",
                  "surprised": "surprised", "annoyed": "annoyed", "sleepy": "sleepy", "nervous": "scared",
                  "proud": "determined", "curious": "confused", "amused": "happy", "confused": "confused",
                  "thinking": "thinking", "analysing": "thinking", "focused": "determined", "disagreeing": "annoyed",
                  "skeptical": "confused"}

    def _sticker_pose(self, f: dict, now: float) -> tuple[str, bool]:
        """Which of the art's poses fits right now, and whether to mirror it (face the other way)."""
        right = self.facing > 0
        if self.mode == "held":
            return ("shocked" if abs(self.drag_v[0]) > 8 else "surprised"), False
        if self.mode == "air":
            if self.vy > 18 * self.sf:
                return "falling", False
            return "jumping", not right  # the jump pose leaps to the right
        if self.mode == "crouch":
            return "determined", False
        if self.mode == "wall":
            return ("shocked" if self.climb is None else "determined"), self.wall_side < 0
        if self.mode == "hang":
            return "waving", not right
        if now < self.dizzy_until:
            return "dizzy", False
        if now < self.annoyed_until and self.astate == "idle":
            return "angry", False
        if self.astate == "listening":
            return "normal", False
        if self.astate == "thinking":
            return "thinking", False
        if self.astate == "acting":
            return "determined", False
        if self.astate == "speaking" or (now < self.emotion_until and self.emotion != "neutral"):
            pose = self._MOOD_POSE.get(self.emotion, "normal")
            if self.astate == "speaking" and pose == "normal":  # talks with its hands, in long takes
                pose = ("normal", "pointing", "normal", "waving")[int(now / 4.5) % 4]
            return pose, False
        if now < self.worried_until:
            return "scared", False
        if now < self.cheer_until:
            return "excited", False
        if now < self.startle_until:
            return "shocked", False
        if now < self.happy_until:
            return ("embarrassed" if f.get("blush") else "happy"), False
        if now < self.sad_until:
            return "sad", False
        act, at = self.activity, now - self.act_start
        if act in ("walk", "chase"):  # gallop: run, leap, run, leap
            return ("running" if act == "chase" else "walking"), not right  # both face right
        if act == "sleep":
            return "sleeping", False
        if act == "yawn":
            return "sleepy", False
        if act == "stretch":
            return "excited", False
        if act == "wave":
            return "waving", False
        if act == "dance":
            return ("happy", "excited", "waving", "excited")[int(at / 3) % 4], False
        if act == "groove":
            return "happy", False
        if act == "watch":
            return ("normal" if int(now / 20) % 4 else "pouting"), False
        if act == "study":
            return "thinking", False
        if act == "peek":
            return "shy", False
        if act == "lookaround":
            return "confused", False
        if act == "sit":
            return ("bored" if self._boredom(now) > 0.5 else "pouting"), False
        if f.get("blush"):
            return "shy", False
        if self._boredom(now) > 0.8:
            return "bored", False
        if f["mouth"] == "smile":
            return "happy", False
        if f["arms"] in ("wave", "wave2") or (now % 45) < 3:  # the odd friendly wave
            return "waving", False
        if f["arms"] == "point":
            return "pointing", False
        if f["look_y"] < 0 or f["eyes"] == "up":
            return "thinking", False
        return "idle", False

    _MOTION = ("walking", "running", "jumping", "falling", "shocked", "surprised")  # quick cuts, no poof
    # a smooth bounce on top of the drawings (from the art's own player): pixels of the source art
    _BOUNCE = {"happy": 7, "excited": 9, "walking": 4, "running": 5}

    def _render_sticker(self, f: dict, now: float) -> None:
        """Play the hand-drawn loops at 12 fps. The run cycle follows the distance actually walked
        (no sliding feet); switching moods plays the poof: old pose squashes into a cloud, the new
        one pops out."""
        pose, flip = self._sticker_pose(f, now)
        art = self.stick
        st = self.anim
        if st is None:
            st = self.anim = {"pose": pose, "flip": flip, "since": now, "x": self.x, "stride": 0.0,
                              "poof": None, "poof_at": -9.0}
        moved = abs(self.x - st["x"])
        st["x"] = self.x
        if pose != st["pose"]:
            old, held = st["pose"], now - st["since"]
            if (old not in self._MOTION and pose not in self._MOTION and held > 1.2
                    and now - st["poof_at"] > 2.5):
                st["poof"] = (old, st["flip"], held, now)
                st["poof_at"] = now
            st["pose"], st["flip"], st["since"] = pose, flip, now
        t = now - st["since"]
        if pose in ("walking", "running"):  # the cycle follows the distance actually covered
            st["stride"] += moved / ((10.0 if pose == "walking" else 16.0) * self.S)
            i = int(st["stride"] * art.loop_len(pose)) % art.loop_len(pose)
        else:
            i = art.index(pose, t)
        sx = sy = 1.0
        poof = -1
        draw_pose, draw_flip = pose, flip
        if st["poof"]:
            old, oflip, old_t, t0 = st["poof"]
            k = int((now - t0) * _stickers.POOF_FPS)
            if k >= art.count["_poof"]:
                st["poof"] = None
                st["since"] = now  # the new mood starts from its first drawing
            elif k < 5:  # old pose squashes down into the cloud
                q = k / 4
                draw_pose, draw_flip, i = old, oflip, art.index(old, old_t)
                sx, sy = 1 + 0.18 * q, 1 - 0.55 * q
                poof = k
            else:  # the new pose pops out
                sx = sy = (0.55, 1.12, 0.96, 1.03, 1.0)[k - 5]
                i, poof = art.index(pose, 0), k
        # smooth bounce between drawings (just moves the picture, at the full frame rate)
        hop = self._BOUNCE.get(draw_pose, 0)
        if pose in ("walking", "running"):
            lift = hop * abs(math.sin(math.pi * st["stride"] * 2))
        else:
            lift = hop * abs(math.sin(math.pi * now))
        lift = int(round(lift * art.size / 340 / 1.45)) if poof < 0 else 0
        if draw_pose == "sad":
            lift = -int(round((3 + 2 * math.sin(2 * math.pi * now * 0.3)) * art.size / 340 / 1.45))
        key = ("sticker", draw_pose, i, draw_flip, sx, sy, poof)
        self.prop_room = 0
        feet = self.top_pad + FEET * self.S + self.S // 2
        if key != self.shown_key:
            self.canvas.itemconfig(self.sprite, image=art.image(draw_pose, i, draw_flip, sx, sy, poof))
            self.shown_key = key
        if lift != st.get("lift"):
            self.canvas.coords(self.sprite, self.w // 2, feet + art.fy_from_bottom - lift)
            st["lift"] = lift
        self.sticker_top = feet - lift - art.top.get(draw_pose, int(art.fy))

    def _pose(self, f: dict, now: float, at: float, breathe: int) -> None:
        """The playful idle activities."""
        a = self.activity
        if a == "hum":
            beat = int(now * 2)
            f.update(look=(-1, 1)[beat % 2], bob=beat % 2, mouth="small" if beat % 4 < 2 else "smile",
                     eyes="closed" if beat % 8 > 5 else "open", arms=("swing1", "swing2")[beat % 2])
        elif a == "bounce":
            f.update(eyes="happy", mouth="smile", arms="up")
        elif a == "spin":
            k = int(at * 10)
            if at < 1.0:
                f.update(look=(-1, 0, 1, 0)[k % 4], arms=("out", "up")[k % 2], eyes="closed" if k % 4 == 2 else "open")
            else:
                f.update(arms="up", eyes="happy", mouth="grin")
        elif a == "sneeze":
            if at < 1.0:
                f.update(body="tall", eyes="half" if at < 0.6 else "closed", mouth="small", arms="down", look_y=-1)
            elif at < 1.3:
                if not self.bubble_shown or "ah" in self.label.cget("text").lower():
                    self.say("Achoo!", 1.2)
                f.update(body="squash", eyes="closed", mouth="open", arms="out", bob=1)
                self.x -= self.facing * 0.8 * self.sf * self.k
            else:
                f.update(eyes="half", mouth="small")
        elif a == "exercise":
            k = int(at * 2)
            f.update(body=("squash", "tall")[k % 2], arms=("out", "up")[k % 2], eyes="closed" if k % 2 else "open",
                     mouth="small" if k % 2 else "", bob=1 - k % 2)
        elif a == "daydream":
            f.update(legs="sit", arms="down", eyes="half", look_y=-1, look=1 if int(now / 4) % 2 else -1,
                     mouth="smile" if (now % 9) < 3 else "", bob=breathe)
        elif a == "lie":
            f.update(body="flat", legs="none", arms="down", look_y=-1, bob=0,
                     eyes="closed" if (now % 10) > 7 else "open", look=(-1, 1)[int(now / 3) % 2])
        elif a == "dangle":
            k = int(now * 2.5)
            f.update(legs=("hang1", "hang2")[k % 2], arms="down", bob=breathe,
                     mouth="smile" if (now % 12) < 4 else "", look=(-1, 0, 1, 0)[int(now / 2.5) % 4])
        elif a == "peekaboo":
            if at < 1.5:
                f.update(arms="cover", mouth="small")
            else:
                if at < 1.6 and not self.bubble_shown:
                    self.say("Boo!", 1)
                f.update(eyes="sparkle", mouth="grin", arms="up")
        elif a == "sigh":
            f.update(arms="down", eyes="half", bob=1 if 0.6 < at < 1.8 else 0, look_y=1, mouth="small" if at < 1 else "")
        elif a == "sulk":
            f.update(legs="sit", arms="hips", eyes="angry" if now < self.annoyed_until else "sad", mouth="frown",
                     look=-self.facing, look_y=1)
        elif a == "edgepeek":
            if at > 0.8 and self.facing > 0:
                f.update(prop="spyglass")
            f.update(look=self.facing, look_y=1, eyes="wide" if at > 0.8 else "open", arms="point" if at > 0.8 else "out",
                     legs=("tap", "stand")[int(now * 3) % 2] if at < 0.8 else "stand",
                     mouth="small" if at > 0.8 else "")
            if 0.8 < at < 0.85 and random.random() < 0.15 and not self.bubble_shown:
                self.say(random.choice(["Whoa, long way down.", "Don't look down…", "Nice view from up here."]), 2)
        elif a == "trip":
            if at < 0.2:
                f.update(body="tall", eyes="wide", arms="flail1", mouth="open")
            elif at < 1.4:
                f.update(body="flat", legs="none", arms="flail2" if at < 0.5 else "down", eyes="x" if at < 0.9 else "closed",
                         mouth="wobble")
            else:
                f.update(eyes="half", mouth="small", arms="down", bob=1 if at < 1.6 else 0)
        elif a == "dizzy":
            f.update(eyes="x", mouth="wobble", arms=("flail1", "flail2")[int(now * 3) % 2], bob=int(now * 4) % 2)
        elif a == "celebrate":
            k = int(at * 6)
            f.update(arms=("up", "wave2")[k % 2], eyes="sparkle" if k % 4 < 2 else "happy", mouth="grin", bob=k % 2,
                     prop="partyhat", pframe=k % 2)
        elif a == "express":
            f["bob"] = breathe
            if (spec := self.library.get(self.idle_expression) if self.library else None):
                self._layer(f, spec, at, now)
        elif a in _PROP_ACTS:
            self._prop_pose(f, now, at, breathe)

    def _prop_pose(self, f: dict, now: float, at: float, breathe: int) -> None:
        """Playing with an item it pulled out (a little poof first)."""
        a = self.activity
        if at < 0.3:
            f.update(prop="poof", pframe=int(at * 8) % 2, arms="out", eyes="wide", mouth="small")
            return
        t = at - 0.3
        if a == "chai":
            sip = (now % 4) < 1.2
            f.update(prop="chai", pframe=int(now * 2) % 2, arms="high" if sip else "out",
                     eyes="closed" if sip else "happy" if (now % 4) < 1.8 else "open", mouth="" if sip else "smile",
                     legs="sit" if self.platform is not None else "stand", bob=breathe)
        elif a == "icecream":
            lick = (now % 2.5) < 0.6
            f.update(prop="icecream", pframe=int(t / 2.5) % 2, arms="high" if lick else "out",
                     mouth="tongue" if lick else "smile", eyes="happy" if lick else "open", bob=breathe)
        elif a == "balloon":
            f.update(prop="balloon", pframe=int(now * 1.5) % 2, arms="high", mouth="smile", look_y=-1, bob=breathe)
        elif a == "bubbles":
            f.update(prop="bubbles", pframe=int(t * 2.5) % 4, arms="high", mouth="small" if int(t * 2.5) % 4 == 0 else "smile",
                     look=1, look_y=-1)
        elif a == "yoyo":
            f.update(prop="yoyo", pframe=int(t * 4) % 4, arms="low", look=1, look_y=1, mouth="smile")
        elif a == "cricket":
            k = int(t * 2.5) % 3
            f.update(prop="bat", pframe=k, arms="up" if k == 0 else "out", eyes="wide" if k == 0 else "open",
                     mouth="grin" if k == 2 else "small", look=1, legs="tap" if k == 1 else "stand")
            if k == 2 and int(t * 2.5) % 6 == 5 and not self.bubble_shown:
                self.say(random.choice(["Six!", "Boundary!", "What a shot!", "Howzat!"]), 1.2)
        elif a == "plane":
            k = min(int(t * 5), 4)
            if k < 4:
                f.update(prop="plane", pframe=k, arms="out" if k else "high", look=1, look_y=-1 if k else 0)
            else:
                f.update(eyes="happy", mouth="smile", look=1, look_y=-1)
        elif a == "kite":
            f.update(prop="kite", pframe=int(now * 1.2) % 4, arms="high", look=1, look_y=-1, mouth="smile", bob=breathe)
        elif a == "watering":
            k = int(t * 1.5)
            f.update(prop="watering", pframe=min(k, 7) if k < 7 else 6 + k % 2, arms="out", look=1, look_y=1,
                     eyes="happy" if k >= 6 else "open", mouth="smile" if k >= 6 else "")
        elif a == "guitar":
            beat = int(now * 3)
            f.update(prop="guitar", pframe=beat % 2, arms=("swing1", "swing2")[beat % 2], bob=beat % 2,
                     eyes="closed" if beat % 8 > 5 else "open", mouth="small" if beat % 4 == 0 else "smile")
        elif a == "camera":
            flash = 1.2 < t < 1.45
            if 1.2 < t < 1.25 and not self.bubble_shown:
                self.say("Say cheese!", 1.2)
            f.update(prop="camera", pframe=1 if flash else 0, arms="out", mouth="grin" if t > 1.45 else "small")
        elif a == "umbrella":
            f.update(prop="umbrella", pframe=int(now * 3) % 2, arms="up", mouth="smile", bob=breathe,
                     look=(-1, 1)[int(now) % 2])

    def _mood_face(self, f: dict, now: float, talking: bool) -> None:
        """Show how it feels: eyes, arms and body follow Claude's mood; the mouth keeps talking."""
        m, phase, quiet = self.emotion, now % 2.4, not talking or not f.get("mouth")
        if m == "happy":
            f.update(eyes="happy" if phase < 1.4 else "open", blush=True)
            if quiet:
                f["mouth"] = "smile"
        elif m == "excited":
            f.update(eyes="sparkle" if phase < 1.6 else "happy", arms=("up", "wave2")[int(now * 4) % 2],
                     bob=int(now * 5) % 2)
            if quiet:
                f["mouth"] = "grin"
        elif m == "playful":
            f.update(eyes="wink" if phase < 0.9 else "open", arms="hips")
            if quiet:
                f["mouth"] = "tongue"
        elif m == "calm":
            f.update(eyes="half" if phase < 1.6 else "closed", arms="down")
            if quiet:
                f["mouth"] = "smile"
        elif m in ("sad", "sympathetic"):
            f.update(eyes="sad", look_y=1 if m == "sad" else 0, arms="down" if m == "sad" else "out")
            if m == "sad" and not f["prop"]:
                f.update(prop="umbrella", arms="up")
            if quiet:
                f["mouth"] = "frown" if m == "sad" else "small"
        elif m == "serious":
            f.update(eyes="half", look=0, arms="hips" if phase < 1.2 else f["arms"])
        elif m == "surprised":
            f.update(eyes="wide", arms="shrug")
            if quiet:
                f["mouth"] = "open"
        elif m == "annoyed":
            f.update(eyes="angry", arms="hips")
            if quiet:
                f["mouth"] = "frown"
        elif m == "sleepy":
            f.update(eyes="half" if phase < 1.8 else "closed", arms="down", bob=int(now % 3 > 1.5))
        elif m == "nervous":
            f.update(look=(-1, 1)[int(now * 3) % 2], arms=("flail1", "down", "flail2", "down")[int(now * 2) % 4])
            if quiet:
                f["mouth"] = "wobble"
        elif m == "proud":
            f.update(eyes="happy", arms="hips", body="tall" if phase < 1.0 else "normal", prop="sunglasses")
            if quiet:
                f["mouth"] = "grin"
        elif m == "curious":
            f.update(eyes="wide", look=self.facing if phase < 1.2 else 0, look_y=-1 if phase > 1.8 else 0, arms="point")

    def _size_dialog(self) -> None:
        """A little window with a slider; the mascot grows or shrinks live as you drag it."""
        if self.size_win is not None and self.size_win.winfo_exists():
            self.size_win.deiconify()
            self.size_win.lift()
            return
        win = self.size_win = tk.Toplevel(self.root)
        win.title(f"{NAME}'s size")
        win.attributes("-topmost", True)
        win.resizable(False, False)
        cur = float(config.setting("mascot_size", config.MASCOT_SIZE))
        var = tk.DoubleVar(value=cur)
        text = tk.StringVar(value=f"{round(cur * 100)}%")
        pending = {"job": None}

        def apply() -> None:
            pending["job"] = None
            size = round(var.get(), 2)
            config.save_setting("mascot_size", size)
            self.set_scale(scale_for(size))

        def changed(_=None) -> None:
            text.set(f"{round(var.get() * 100)}%")
            if pending["job"]:
                win.after_cancel(pending["job"])
            pending["job"] = win.after(120, apply)

        tk.Label(win, text="Mascot size", font=("Segoe UI Semibold", 10)).pack(padx=14, pady=(10, 0))
        tk.Scale(win, from_=0.4, to=3.0, resolution=0.05, orient="horizontal", length=260, showvalue=False,
                 variable=var, command=changed).pack(padx=14)
        row = tk.Frame(win)
        row.pack(fill="x", padx=14, pady=(0, 10))
        tk.Label(row, textvariable=text, width=6, anchor="w").pack(side="left")
        tk.Button(row, text="Reset", command=lambda: (var.set(1.0), changed())).pack(side="right")
        win.update_idletasks()
        win.geometry(f"+{int(self.x - win.winfo_width() / 2)}+{max(0, int(self.y - FEET * self.S - win.winfo_height() - 40))}")

    def set_scale(self, scale: int) -> None:
        """Resize the mascot on the fly (everything is measured in self.S grid pixels)."""
        if scale == self.S:
            return
        self.S = scale
        self.sf = scale / 5
        self.half = 5 * scale
        self.g = 0.9 * self.sf
        self.w, self.h = SW * scale, SH * scale
        self.top_pad = 0
        if self.stick is not None:
            try:
                self.stick = _stickers.Stickers(int(17 * scale), KEY)
                self.top_pad = 8 * scale
                self.h += self.top_pad
                self.anim = None
            except Exception:
                log.exception("Couldn't rescale the mascot art")
        self.canvas.config(width=self.w, height=self.h)
        if self.rig is not None:
            self.root.geometry(f"{self.w}x{self.h}+{int(self.x - self.w / 2)}+{int(self.y - FEET * scale)}")
        self.canvas.coords(self.sprite, 0, 0)
        self.cache.clear()
        self.shown_key = None
        self.label.sf = self.sf
        self.label.wrap = int(250 * self.sf)
        self.placed = None
        self._place()
        if self.bubble_shown:
            self.bubble_pos = None
            self._place_bubble()

    def _show_rig(self) -> None:
        """Draw the critter and move its window, both at once."""
        if self.hidden or self.housed or self.at_desk:
            return
        x, y = self.x - self.w / 2, self.y - FEET * self.S
        pos = (math.floor(x), math.floor(y))
        picture = self.rig.draw(self.S, x - pos[0], y - pos[1])
        if picture is None and pos == self.placed:
            return
        self.placed = pos
        if not self.layer.show(picture, *pos):
            log.warning("Soft edges aren't available here; using the simple mascot window")
            self.rig = self.layer = self.placed = self.shown_key = None
            self.root.attributes("-transparentcolor", KEY)

    def _place(self) -> None:
        if self.rig is not None:
            return self._show_rig()
        pos = (int(self.x - self.w / 2), int(self.y - FEET * self.S - self.top_pad))
        if pos != self.placed and not self.hidden and not self.at_desk:
            self.root.geometry(f"{self.w}x{self.h}+{pos[0]}+{pos[1]}")
            self.placed = pos

    # -- inside JuniperAI ---------------------------------------------------------------
    def house(self, on: bool) -> None:
        """Step into the app window (the desktop mascot, bubble and corner go away) or back out onto the desktop."""
        if on == self.housed:
            return
        self.housed = on
        if on:
            self.root.withdraw()
            self.bubble.withdraw()
            self.bubble_shown = False
            if self.room_view:
                self.room_view.hide()
            self.mode, self.vx, self.vy, self.platform = "ground", 0.0, 0.0, None
            self.climb, self.skid_v = None, 0.0
            if self.activity in ("walk", "chase", "watch"):
                self._set_activity("idle", 2)
        else:
            self.house_said, self.house_spot = ("", 0.0), ""
            self.mode, self.platform, self.vx, self.vy = "ground", None, 0.0, 0.0
            self.climb, self.skid_v = None, 0.0
            self.y = float(self.wa[3])
            if not self.hidden:
                self.root.deiconify()
            self.placed = None
            self._set_activity("idle", 1)
        self._wake()

    def house_use(self, piece: str) -> bool:
        """In the app's room: go to a piece and use it, as she does on the desktop (her feelings remember it)."""
        if self.room is None or piece not in self.room.pieces:
            return False
        use = self.room.piece(piece)[4]
        self.did[piece] = time.monotonic()
        if self.heart:
            self.heart.went(piece)
        act = "desk" if piece == "desk" else "watering" if use == "water" else use
        self.house_spot = piece
        self._set_activity(act, {"rest": random.uniform(20, 60), "desk": random.uniform(8, 16), "water": 6.5,
                                 "read": random.uniform(10, 20)}.get(use, random.uniform(6, 12)))
        self._wake()
        return True

    def frame(self):
        """(her picture right now as premultiplied BGRA, how far down in it her feet are) for the app, or None."""
        if self.rig is None:
            return None
        if (pic := self.rig.draw(self.S)) is not None:
            self._frame = pic
        return None if self._frame is None else (self._frame, FEET * self.S)

    def _place_bubble(self) -> None:
        if self.housed:
            return
        self.bubble.update_idletasks()
        bw, bh = self.bubble.winfo_reqwidth(), self.bubble.winfo_reqheight()
        bx = int(min(max(self.x - bw / 2, self.wa[0] + 4), self.wa[2] - bw - 4))
        self.label.aim(self.x - bx)  # the tail points at the mascot, even when the box is pushed aside
        bw, bh = self.bubble.winfo_reqwidth(), self.bubble.winfo_reqheight()
        # just above its head (the window is taller than the body, to leave room for props),
        # higher when it's holding something up there
        if self.stick is not None:
            head = self.y - FEET * self.S - self.top_pad + self.sticker_top + 3 * self.S
        else:
            head = self.y - (FEET - PT - 3 - 2 * (self.shown_key is not None and self.shown_key[4] in ("sit", "hang1", "hang2"))) * self.S
        off = head - bh + 1 * self.S - self.prop_room * self.S - 1 - self.y
        if self.bubble_off is None or self.bubble_pos is None:
            self.bubble_off = off
        self.bubble_off += (off - self.bubble_off) * (1 - math.exp(-14 * self.dt))  # glide when a prop comes out
        by = round(self.y + self.bubble_off)
        if by < self.wa[1]:
            by = int(self.y + 4)
        if (bx, by) != self.bubble_pos:
            self.bubble.geometry(f"+{bx}+{by}")
            self.bubble_pos = (bx, by)


# -- phone pairing window --------------------------------------------------------------
def pairing_window(root: tk.Tk, phone) -> None:
    """Shows a one-time login code; it works only while this window is open."""
    win = tk.Toplevel(root)
    win.title("Connect your phone")
    bg, fg, accent = "#14100d", "#f3e6dc", "#f0a37f"
    win.configure(bg=bg)
    win.attributes("-topmost", True)
    win.resizable(False, False)
    tk.Label(win, text="1. On your phone, open the JuniperAI app (Android), or Safari or Chrome, and use", bg=bg, fg=fg,
             font=("Segoe UI", 10)).pack(padx=24, pady=(18, 2), anchor="w")
    tk.Label(win, text=phone.address, bg=bg, fg=accent, font=("Consolas", 16, "bold")).pack(padx=24, anchor="w")
    tk.Label(win, text="   It warns the connection isn't private: expected, this PC made its own certificate.\n"
                       "   iPhone: Show Details → visit this website.  Android: Advanced → Proceed.",
             bg=bg, fg="#a8988c", font=("Segoe UI", 9), justify="left").pack(padx=24, pady=(2, 10), anchor="w")
    tk.Label(win, text="2. Type this login code on the phone", bg=bg, fg=fg,
             font=("Segoe UI", 10)).pack(padx=24, anchor="w")
    code = tk.Label(win, bg=bg, fg=accent, font=("Consolas", 40, "bold"))
    code.pack(padx=24, pady=(2, 0))
    status = tk.Label(win, bg=bg, fg="#a8988c", font=("Segoe UI", 9))
    status.pack()
    tk.Label(win, text="3. Then add it to your home screen. iPhone: Share → Add to Home Screen.\n"
                       "   Android: ⋮ → Add to Home screen.\n\n"
                       "Phone and PC must be on the same Wi-Fi. Never tell anyone this code.",
             bg=bg, fg=fg, font=("Segoe UI", 9), justify="left").pack(padx=24, pady=(10, 8), anchor="w")
    if phone.error:
        tk.Label(win, text=f"Phone server isn't running: {phone.error}", bg=bg, fg="#ff7b72",
                 font=("Segoe UI", 9), wraplength=380).pack(padx=24)
    state = {"until": 0.0, "paired": False}

    def fresh() -> None:
        state["paired"] = False
        code.config(text=" ".join(phone.new_otp()), fg=accent)
        state["until"] = time.monotonic() + 600

    def tick() -> None:
        if not win.winfo_exists():
            return
        if state["paired"]:
            code.config(text="✓ connected", fg="#7ee787")
            status.config(text="Your phone is logged in. You can close this.")
        else:
            left = int(state["until"] - time.monotonic())
            if left <= 0 or phone.otp is None:
                status.config(text="Code expired or used.")
            else:
                status.config(text=f"works once · expires in {left // 60}:{left % 60:02d}")
        win.after(500, tick)

    def paired() -> None:
        state["paired"] = True

    def logout_all() -> None:
        phone.new_token()
        status.config(text="All phones logged out.")

    def close() -> None:
        phone.clear_otp()
        phone.on_paired = lambda: None
        win.destroy()

    phone.on_paired = paired
    row = tk.Frame(win, bg=bg)
    row.pack(pady=(4, 16))
    tk.Button(row, text="New code", command=fresh).pack(side="left", padx=4)
    tk.Button(row, text="Log out all phones", command=logout_all).pack(side="left", padx=4)
    tk.Button(row, text="Close", command=close).pack(side="left", padx=4)
    win.protocol("WM_DELETE_WINDOW", close)
    fresh()
    tick()


# -- app ------------------------------------------------------------------------
def _single_instance() -> bool:
    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\ClaudeVoiceMascot")
    return ctypes.windll.kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def main() -> int:
    logging.basicConfig(filename=config.LOG_FILE, level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", encoding="utf-8")
    if sys.stdout is None or sys.stderr is None:  # pythonw has no console
        sink = open(config.LOG_FILE, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or sink
        sys.stderr = sys.stderr or sink
    if "--after" in sys.argv:  # restarting: let the old copy finish first
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype, k32.WaitForSingleObject.argtypes = wt.HANDLE, [wt.HANDLE, wt.DWORD]
        if old := k32.OpenProcess(0x100000, False, int(sys.argv[sys.argv.index("--after") + 1])):  # SYNCHRONIZE
            k32.WaitForSingleObject(old, 15000)
    if not _single_instance():
        return 0
    log.info("Performance: %s (%d cores, %.0f GB memory)", "light" if config.LIGHT else "full", perf.cores(), perf.ram_gb())
    from .main import Assistant, BrainError, _dpi_aware
    from .screen import ScreenWatcher

    _dpi_aware()
    sys.setswitchinterval(0.001)  # background threads hand over quickly, so the animation isn't held up
    root = tk.Tk()
    root.title("JuniperAI")
    dpi = user32.GetDpiForSystem() if hasattr(user32, "GetDpiForSystem") else 96
    scale = scale_for(float(config.setting("mascot_size", config.MASCOT_SIZE)))
    events: queue.Queue[tuple[str, str]] = queue.Queue()
    holder: dict = {}

    def emit(kind: str, data: str = "") -> None:
        events.put((kind, data))

    def quit_app() -> None:
        if b := holder.get("buddy"):
            b.stop()  # the desk mascot's eyes stop following her at once
        a = holder.get("a")
        if a:
            a.stop()
            a.close()
        root.destroy()
        os._exit(0)

    def goodbye() -> None:
        """Quit, with a word and a little hop away first. Never more than about three seconds, never a question,
        and a second Quit (or a menu click while it talks) ends it at once."""
        if box.get("leaving") or not (a := holder.get("a")):
            quit_app()
            return
        box["leaving"] = True
        line = a.farewell()
        mascot.on_event("mood", "sad")
        mascot.say(line, None)
        mascot.dodge()
        threading.Thread(target=lambda: a.speaker.say(line, "playful"), name="goodbye", daemon=True).start()
        root.after(int(1000 * min(3.2, 1.2 + len(line) / 20)), quit_app)

    def upgrade() -> None:
        """A small, tested change to its own code, applied while you're away (selfwork.safe)."""
        from . import selfwork

        def run() -> None:
            try:
                p = selfwork.pending()
                backup = selfwork.apply(by_itself=True)
            except Exception as exc:
                log.info("Didn't try out its change: %s", exc)
                return
            if a := holder.get("a"):
                a.outcomes.mark(p["title"])  # to see later whether it made her talk land better
                a.identity.record("app improved", f"You improved your own code while the user was away: {p['title']}")
                a.identity.to_share(f"While you were away I upgraded myself a little: {p['title']}. If you don't like it, "
                                    "it's under Own time, Its improvements to the app, Undo.", 0.9)
            root.after(0, lambda: restart("Trying out an upgrade, back in a moment.", backup))

        threading.Thread(target=run, name="self-upgrade", daemon=True).start()

    def set_performance(mode: str) -> None:
        """Remember the mode and start again in it (the speech models are chosen at the start)."""
        config.save_setting("performance", mode)
        restart("Restarting in the new mode, back in a moment.")

    def backups_menu(parent) -> tk.Menu:
        """Copies of its memory and character: make one, look at them, go back to one."""
        from .keep import Backups

        keep = Backups(config.ROOT, config.BACKUPS, config.WORKSHOP / "Own projects")

        def make() -> None:
            try:
                if a := holder.get("a"):
                    a.heart.save(now=True)
                keep.make()
                mascot.say("Backed up.", 3)
            except Exception as exc:
                log.exception("Backup failed")
                mascot.say(f"The backup didn't work: {exc}", 6)

        def show() -> None:
            config.BACKUPS.mkdir(exist_ok=True)
            os.startfile(config.BACKUPS)

        def restore(name: str) -> None:
            from tkinter import messagebox

            if not messagebox.askyesno("Go back to a backup", f"Put back {NAME}'s memory, character, feelings, tasks and room "
                                       f"as they were on {name[:10]} at {name[11:16].replace('.', ':')}?\n\nWhat there is now is "
                                       "backed up first. The app restarts.", parent=root):
                return
            try:
                if a := holder.get("a"):
                    a.heart.save(now=True)
                keep.ask_restore(name)
            except Exception as exc:
                log.exception("Restore failed")
                mascot.say(f"That didn't work: {exc}", 6)
                return
            restart("Going back to that day, one moment.")

        def fill() -> None:
            menu.delete(0, "end")
            menu.add_command(label="Back up now (also done daily)", command=make)
            menu.add_command(label="Open the backups folder", command=show)
            if names := keep.names():
                menu.add_separator()
                for n in names[:12]:
                    menu.add_command(label=f"Go back to {n[:10]}, {n[11:16].replace('.', ':')}…", command=lambda n=n: restore(n))

        menu = tk.Menu(parent, tearoff=0, postcommand=fill)
        return menu

    def projects_menu(parent) -> tk.Menu:
        """What it's working on for itself: look at it, or stop it."""
        def fill() -> None:
            menu.delete(0, "end")
            v = a.ventures if (a := holder.get("a")) else None
            mine = v.all("active", "resting", "finished") if v else []
            if not mine:
                menu.add_command(label="None yet", state="disabled")
            for p in mine[-12:]:
                one = tk.Menu(menu, tearoff=0)
                one.add_command(label=f"Goal: {p['goal'][:90]}", state="disabled")
                if p["progress"]:
                    one.add_command(label=f"Last: {p['progress'][-1]['what'][:90]}", state="disabled")
                one.add_command(label="Open its folder", command=lambda p=p: os.startfile(v.folder(p)))
                if p["status"] == "active":
                    one.add_command(label="Spend time on it now", command=lambda p=p: mascot.say(
                        "On it." if a.start_own(p["name"]).startswith("started") else "Not now, I'm in the middle of something.", 3))
                    one.add_command(label="Pause it", command=lambda p=p: v.apply({"op": "rest", "name": p["name"]}))
                elif p["status"] == "resting":
                    one.add_command(label="Pick it up again", command=lambda p=p: v.apply({"op": "resume", "name": p["name"]}))
                menu.add_cascade(label=f"{p['name']} ({p['status']})", menu=one)

        menu = tk.Menu(parent, tearoff=0, postcommand=fill)
        return menu

    def changes_menu(parent) -> tk.Menu:
        """A change it proposes to its own code: nothing happens to the app without a click here."""
        from . import selfwork

        def fill() -> None:
            menu.delete(0, "end")
            p, old = selfwork.pending(), selfwork.last()
            menu.add_command(label=f"Look at: {p['title'][:70]}…" if p else "Nothing proposed at the moment",
                             state="normal" if p else "disabled", command=lambda: look(p))
            if not p and (a := holder.get("a")):
                menu.add_command(label="Look for something to improve now (works on a copy)", command=lambda: (
                    mascot.say("I'm in the middle of something.", 3) if a.studio.busy() else a.studio.run_due("improve")))
            if old:
                menu.add_command(label=f"Undo: {selfwork.title(old)[:70]}…", command=lambda: undo(old))
            menu.add_command(label="Development history", command=lambda: show_page(
                "Development history", lambda a: selfwork._read(config.WORKSHOP / "Development history.md") or "Nothing yet."))

        def look(p: dict) -> None:
            win = tk.Toplevel(root)
            win.title(f"A change {NAME} proposes to her own code")
            win.geometry("860x620")
            head = tk.Label(win, justify="left", anchor="w", wraplength=820, font=("Segoe UI", 10), text=(
                f"{p['title']}\n\nWhy: {p.get('why') or '-'}\nWhat could go wrong: {p.get('risk') or '-'}\nNot checked: "
                f"{p.get('unchecked') or '-'}\nTests: {p.get('tests') or '-'}\n\nThis code would run as part of the app, with everything the "
                "app may do. Apply it only if you're happy with the lines below (red goes, green comes)."))
            head.pack(fill="x", padx=14, pady=10)
            row = tk.Frame(win)
            row.pack(side="bottom", fill="x", padx=14, pady=10)
            text = tk.Text(win, font=("Consolas", 9), wrap="none")
            bar = tk.Scrollbar(win, command=text.yview)
            text.configure(yscrollcommand=bar.set)
            bar.pack(side="right", fill="y")
            text.pack(fill="both", expand=True, padx=(14, 0))
            for tag, colour in (("+", "#1a7f37"), ("-", "#cf222e"), ("@", "#6e7781")):
                text.tag_configure(tag, foreground=colour)
            for line in p["diff"].splitlines(True):
                text.insert("end", line, line[0] if line[:1] in "+-@" and line[:1] else "")
            text.configure(state="disabled")

            def yes() -> None:
                for b in row.winfo_children():
                    b.configure(state="disabled")

                def run() -> None:
                    try:
                        title = (selfwork.pending() or {}).get("title", "")
                        backup, said = selfwork.apply(), ""
                        if (a := holder.get("a")) and title:
                            a.outcomes.mark(title)
                    except Exception as exc:
                        log.exception("The change could not be applied")
                        backup, said = None, f"It wasn't applied: {exc}"
                    root.after(0, lambda: done(backup, said))

                threading.Thread(target=run, name="apply-change", daemon=True).start()

            def done(backup, said: str) -> None:
                if win.winfo_exists():
                    win.destroy()
                if backup is None:
                    mascot.say(said, 10)
                    return
                if a := holder.get("a"):
                    a.identity.record("app improved", f"The user approved your change: {p['title']}")
                restart("Trying out the change, back in a moment.", backup)

            def no() -> None:
                selfwork.decline(p["title"])
                if a := holder.get("a"):
                    a.identity.record("change declined", f"The user decided against your change: {p['title']}")
                win.destroy()

            tk.Button(row, text="Apply and restart", command=yes).pack(side="right", padx=4)
            tk.Button(row, text="No, throw it away", command=no).pack(side="right", padx=4)
            tk.Button(row, text="Decide later", command=win.destroy).pack(side="right", padx=4)

        def undo(old) -> None:
            from tkinter import messagebox

            from .guard import undo as put_back

            if messagebox.askyesno("Undo a change", f"Put back the code from before “{selfwork.title(old)}”? The app restarts.", parent=root):
                put_back(config.ROOT, old)
                restart("Putting the old version back.")

        menu = tk.Menu(parent, tearoff=0, postcommand=fill)
        return menu

    def show_abilities() -> None:
        from . import abilities

        show_page("What Juniper can do", abilities.page)

    def show_page(name: str, page) -> None:
        if a := holder.get("a"):
            path = config.WORKSHOP / f"{name}.md"
            config.WORKSHOP.mkdir(exist_ok=True)
            path.write_text(page(a), encoding="utf-8")
            result = a.desk.run({"op": "show", "path": str(path)})
            if result.startswith("failed"):
                mascot.say(result, 6)

    def restart(line: str, change=None) -> None:
        mascot.say(line, 3)

        def again() -> None:
            # the new copy waits for this one to be gone: only one may run
            if change is not None:  # new code: guard.py starts it, and goes back if it doesn't come up
                from .selfwork import restart as guarded

                guarded(change, os.getpid())
            else:
                subprocess.Popen([sys.executable, "-m", "claude_voice.app", "--after", str(os.getpid())],
                                 cwd=config.ROOT, creationflags=0x08000000)
            quit_app()

        root.after(1500, again)

    def toggle_listening(on: bool) -> None:
        if (a := holder.get("a")):
            a.paused = not on
            mascot.say("I'm listening again." if on else "Okay, I've stopped listening.", 2.5)

    def toggle_gestures(on: bool) -> None:
        if (a := holder.get("a")):
            mascot.say(a.gestures.set(on).capitalize() + ".", 2.5)

    def set_commentary(mode: str) -> None:
        if (a := holder.get("a")):
            a.set_commentary(mode)
        else:
            config.save_setting("commentary", mode)
        mascot.say({"off": "I'll keep quiet unless you ask.", "sometimes": "I'll chime in now and then.",
                    "often": "I'll speak up more."}[mode], 2.5)

    def set_ambient(on: bool) -> None:
        if (a := holder.get("a")):
            a.set_ambient(on)
        else:
            config.save_setting("ambient", on)
        mascot.say("I'll answer when something sounds meant for me." if on else
                   "I'll wait for you to say my name.", 3)

    def set_own_time(on: bool) -> None:
        if (a := holder.get("a")):
            a.studio.set(on)
        else:
            config.save_setting("own_time", on)
        mascot.say("I'll reflect and explore in quiet moments." if on else "I'll stick to what we do together.", 3)

    def window(op: str, on: bool = True) -> None:
        """Her own window: on/off, hide, pause, stop."""
        if op == "on":
            config.save_setting("her_window", on)
            text = "I'll watch and read in my own little window now and then." if on else "No more watching in my window."
            if not on and (a := holder.get("a")):
                a.studio.window("stop")
        elif (a := holder.get("a")):
            text = a.studio.window(op, on)
        elif op in ("hide", "pause"):
            config.save_setting("window_hidden" if op == "hide" else "window_paused", on)
            text = "Okay."
        else:
            text = "Nothing's running in my window."
        for k, var in getattr(mascot, "window_vars", {}).items():
            var.set(bool(config.setting(k, k == "her_window")))
        mascot.say(text, 3)

    def her_chrome() -> None:
        """Her Chrome folder, opened as a normal Chrome for you: sign her in to the accounts you made for her."""
        from .browsing import open_for_you

        mascot.say("Opening my Chrome for you. My window steps aside first.", 4)

        def run() -> None:
            try:
                emit("note", open_for_you())
            except Exception as exc:
                log.exception("Opening her Chrome failed")
                emit("note", f"I couldn't open my Chrome: {exc}")
        threading.Thread(target=run, name="her-chrome", daemon=True).start()

    def explore() -> None:
        if (a := holder.get("a")):
            a.explore_now()
            mascot.say("Off to look into something. I'll tell you how it goes.", 4)

    def set_starts(on: bool) -> None:
        if (a := holder.get("a")):
            a.set_starts(on)
        else:
            config.save_setting("starts", on)
        mascot.say("I'll speak up when I have something." if on else "I'll wait for you to start.", 3)

    def set_quiet(on: bool) -> None:
        config.save_setting("quiet_hours", config.NIGHT if on else None)
        mascot.say("I won't start anything from 11 pm to 8 am, except reminders you set." if on else
                   "No quiet hours. Late at night I'll only pipe up if you're clearly up.", 4)

    def notebook() -> None:
        config.WORKSHOP.mkdir(exist_ok=True)
        os.startfile(config.WORKSHOP)
        if not any(config.WORKSHOP.rglob("*.md")):
            mascot.say("It's empty so far.", 3)

    def set_drafts(on: bool) -> None:
        if (a := holder.get("a")):
            a.set_drafting(on)
        else:
            config.save_setting("drafts", on)
        mascot.say("I'll draft replies in your chats for you to send." if on else
                   "I won't type in your chats unless you ask.", 3)

    def reset() -> None:
        if (a := holder.get("a")):
            threading.Thread(target=a.brain.reset, daemon=True).start()
            mascot.say("Fresh conversation.", 2)

    def listen() -> None:
        if (a := holder.get("a")):
            a.paused = False
            mascot.listening_var.set(True)
            a.listen_now()

    phone = None
    if config.REMOTE:
        from .remote import PhoneServer

        phone = PhoneServer(lambda: holder.get("a"), lambda: dict(mascot.phone_state), config.REMOTE_PORT)

    def show_phone() -> None:
        if phone is None:
            mascot.say("The phone app is turned off (CLAUDE_VOICE_REMOTE=0).", 4)
            return
        if phone.error:
            mascot.say("The phone server couldn't start: " + phone.error, 6)
            return
        pairing_window(root, phone)

    def show_voice() -> None:
        voice_window(root, mascot, holder)

    box: dict = {}

    def show_type_box() -> None:
        """The written conversation now lives in JuniperAI; the small window below stays as "compact chat"."""
        hub.show("conversation")

    def show_compact_chat() -> None:
        """The written chat: history, Enter sends, Esc hides. She answers here in writing, leaves notes here when she has
        something of her own, and asks here when something really needs your yes."""
        if (w := box.get("win")) is not None and w.winfo_exists():
            hub.sigs.pop("conversation", None)
            w.deiconify()
            w.lift()
            w.focus_force()
            box["entry"].focus_set()
            fill_chat()
            return
        bg, fg, accent, dim = "#14100d", "#f3e6dc", "#f0a37f", "#a8988c"
        win = tk.Toplevel(root)
        win.title(f"Chat with {NAME}")
        win.configure(bg=bg)
        win.attributes("-topmost", True)
        win.geometry("480x560")
        win.minsize(360, 300)
        bottom = tk.Frame(win, bg=bg)
        bottom.pack(side="bottom", fill="x", padx=10, pady=(4, 10))
        asks = tk.Frame(win, bg=bg)
        asks.pack(side="bottom", fill="x", padx=10)
        status = tk.Label(win, text="", bg=bg, fg=dim, font=("Segoe UI", 9, "italic"), anchor="w")
        status.pack(side="bottom", fill="x", padx=12)
        text = tk.Text(win, bg="#1b1511", fg=fg, wrap="word", relief="flat", font=("Segoe UI", 11), padx=10, pady=8,
                       spacing1=2, spacing3=6, cursor="arrow")
        bar = tk.Scrollbar(win, command=text.yview)
        text.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        text.pack(fill="both", expand=True, padx=(10, 0), pady=(10, 4))
        text.tag_configure("her", foreground=accent, font=("Segoe UI", 10, "bold"))
        text.tag_configure("you", foreground=dim, font=("Segoe UI", 10, "bold"))
        text.tag_configure("own", foreground=dim, font=("Segoe UI", 9, "italic"))
        text.tag_configure("time", foreground="#6f6259", font=("Segoe UI", 8))
        text.tag_configure("live", foreground=dim)
        entry = tk.Entry(bottom, bg="#241c17", fg=fg, insertbackground=accent, relief="flat", font=("Segoe UI", 11))
        entry.pack(side="left", fill="x", expand=True, ipady=6)
        aloud = tk.BooleanVar(value=bool(config.setting("chat_aloud", False)))
        tk.Checkbutton(bottom, text="say it aloud", variable=aloud, bg=bg, fg=dim, selectcolor=bg, activebackground=bg,
                       activeforeground=fg, font=("Segoe UI", 9), command=lambda: config.save_setting("chat_aloud", aloud.get())
                       ).pack(side="right", padx=(8, 0))

        def send(_e=None) -> None:
            said = entry.get().strip()
            if not said:
                return
            entry.delete(0, "end")
            if (a := holder.get("a")):
                status.config(text=f"{NAME} is writing…")
                a.typed(said)
            else:
                mascot.say("Still waking up, give me a few seconds.", 3)

        entry.bind("<Return>", send)
        win.bind("<Escape>", lambda e: win.withdraw())
        win.protocol("WM_DELETE_WINDOW", win.withdraw)
        box.update(win=win, entry=entry, text=text, status=status, asks=asks, shown=0, day="")
        fill_chat()
        win.update_idletasks()
        x = max(0, min(int(mascot.x) - win.winfo_width() // 2, root.winfo_screenwidth() - win.winfo_width()))
        y = max(0, min(int(mascot.y) - win.winfo_height() - int(mascot.S) * 30, root.winfo_screenheight() - win.winfo_height() - 60))
        win.geometry(f"+{x}+{y}")
        win.focus_force()
        entry.focus_set()

    def fill_chat() -> None:
        """Add what's new in the history to the window, and Yes/No buttons if she's waiting for an answer."""
        a, text = holder.get("a"), box.get("text")
        if a is None or text is None or not text.winfo_exists():
            return
        new, total, redraw = a.chat.since(box["shown"])  # by total: a full history's length stops changing
        if redraw:
            box["day"] = ""
            text.configure(state="normal")
            text.delete("1.0", "end")
        box["shown"] = total
        text.configure(state="normal")
        if (old := text.tag_ranges("live")):  # what she was writing gives way to the finished line
            text.delete(old[0], old[-1])
        for m in new[-200:]:
            day = m["at"][:10]
            if day != box["day"]:
                box["day"] = day
                text.insert("end", f"{datetime.strptime(day, '%Y-%m-%d'):%A %d %B}\n", "time")
            who = "You" if m["who"] == "you" else NAME
            text.insert("end", f"{who}  ", "you" if m["who"] == "you" else "her")
            text.insert("end", m["at"][11:16] + ("  · on her own" if m["kind"] in ("note", "glance") else "") + "\n", "time")
            text.insert("end", m["text"] + "\n", "own" if m["kind"] == "glance" else "")
            if m["who"] == "her":
                box["status"].config(text="")
        if (live := a.chat.live):
            text.insert("end", f"{NAME}  ", ("her", "live"))
            text.insert("end", "writing…\n", ("time", "live"))
            text.insert("end", live + "\n", "live")
        text.configure(state="disabled")
        text.see("end")
        a.chat.unread = 0 if box["win"].winfo_viewable() else a.chat.unread
        for b in box["asks"].winfo_children():
            b.destroy()
        items = a.chat.items
        if items and items[-1]["who"] == "you":  # answered, timed out or moved on: no stale buttons
            box["ask"] = None
        if (ask := box.get("ask")) is not None:
            def answer(yes: bool) -> None:
                box["ask"] = None
                ask(yes)
                fill_chat()
            tk.Button(box["asks"], text="Yes", width=8, command=lambda: answer(True)).pack(side="left", pady=4)
            tk.Button(box["asks"], text="No", width=8, command=lambda: answer(False)).pack(side="left", padx=6, pady=4)

    def chat_ask(m: dict, answer) -> None:
        """From a worker thread: she needs a yes. The "chat" event that follows opens the window on the main thread."""
        box["ask"] = answer

    def documents_menu(parent) -> tk.Menu:
        """Which folders may be searched, and the open panels."""
        from tkinter import filedialog

        from .documents import DocError, Library

        def add() -> None:
            if not (folder := filedialog.askdirectory(parent=root, title="A folder Juniper may search for documents", mustexist=True)):
                return
            try:
                folder = Library.check_folder(folder)
            except DocError as exc:
                mascot.say(f"{exc}.", 6)
                return
            Library(None).allow(folder)
            mascot.say(f"I can look through {folder.name} when you ask. I only read; what we discuss goes to Claude.", 6)

        def fill() -> None:
            menu.delete(0, "end")
            menu.add_command(label="Let it search a folder…", command=add)
            for f in Library.folders():
                menu.add_command(label=f"Stop searching {f}", command=lambda f=f: Library(None).disallow(f))
            if mascot.panels and mascot.panels.live():
                menu.add_separator()
                menu.add_command(label="Use panels with the keyboard   Ctrl+Alt+D", command=mascot.panels.take_keys)
                menu.add_command(label="Side by side", command=lambda: mascot.panels.arrange("side by side"))
                menu.add_command(label="Stack", command=lambda: mascot.panels.arrange("stack"))
                menu.add_command(label="Close all panels", command=lambda: mascot.panels.close(None))

        menu = tk.Menu(parent, tearoff=0, postcommand=fill)
        return menu

    def hotkey() -> None:
        """Ctrl+Alt+C anywhere opens the type box, Ctrl+Alt+D goes to the document panels (Windows hotkeys, on their own thread)."""
        from ctypes import wintypes

        u32 = ctypes.windll.user32
        if not u32.RegisterHotKey(None, 1, 0x0002 | 0x0001 | 0x4000, ord("C")):  # ctrl, alt, no repeat
            log.warning("Ctrl+Alt+C is taken by another app; use the menu to type")
            return
        u32.RegisterHotKey(None, 2, 0x0002 | 0x0001 | 0x4000, ord("D"))
        u32.RegisterHotKey(None, 3, 0x0002 | 0x0001 | 0x4000, ord("J"))  # JuniperAI
        msg = wintypes.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:  # WM_HOTKEY
                root.after(0, show_type_box if msg.wParam == 1 else (lambda: hub.show()) if msg.wParam == 3
                           else lambda: mascot.panels and mascot.panels.take_keys())

    threading.Thread(target=hotkey, name="type-hotkey", daemon=True).start()

    def set_brain(model, effort) -> None:
        """Her model and effort, from the settings: saved, and used from her next message (a fresh conversation)."""
        if model is not None:
            config.MODEL = model
            config.save_setting("model", model)
        if effort is not None:
            config.EFFORT = effort
            config.save_setting("effort", effort)
        log.info("Brain set to %s, effort %s", config.MODEL, config.EFFORT or "default")
        if (a := holder.get("a")):
            for b in (a.brain, getattr(a, "observer", None)):
                if b is not None:
                    b.model = config.MODEL
                    threading.Thread(target=b.reset, daemon=True).start()
        mascot.say(f"{config.MODELS.get(config.MODEL, config.MODEL)}, {config.EFFORT or 'default'} effort, from my next message.", 3)

    def desk_action(act: dict) -> str:
        """The desk mascot: play a video on its screens, stop it, hop over there or come back."""
        buddy = holder.get("buddy")
        if buddy is None:
            return "the desk mascot link is off (CLAUDE_VOICE_DESK_MASCOT=0)"
        if not buddy.linked:
            return "the desk mascot isn't linked: it needs to be plugged in by USB (or on Wi-Fi) with its new sketch"
        op = str(act.get("op") or "").lower()
        if op == "video":
            return desk_video(str(act.get("path") or ""), bool(act.get("sound", True)))
        if op == "stop":
            if buddy.busy == "video":
                buddy.stop_show()
                return "stopped the video on the desk mascot"
            return "nothing was playing on the desk mascot"
        if op == "visit":
            emit("trick", "desk")
            return "hopping over to the desk mascot (you walk across its two screens, then come back)"
        if op in ("open", "tab"):
            return desk_tab(str(act.get("url") or act.get("target") or ""))
        if op == "close":
            if buddy.showing == "tab":
                buddy.stop_show()
                return "closed the page on the desk mascot"
            return "no page was open on the desk mascot"
        if op == "screen":  # the page onto the PC screen instead
            url = mascot.browser.url if mascot.browser is not None else ""
            if not url.startswith("http"):
                return "no page is open on the desk mascot"
            buddy.stop_show()
            os.startfile(url)
            return f"opened {url} on the PC screen and closed it on the desk mascot"
        if op == "back":
            emit("trick", "desk_back")
            return "coming back from the desk mascot" if mascot.at_desk else "you're not at the desk mascot"
        return f"unknown desk op {op!r}: video, stop, open, close, screen, visit or back"

    def desk_tab(url: str) -> str:
        """Open a page on the desk mascot's left screen, in its small browser; "" if it can't take it now (the
        link then opens on the PC as usual)."""
        from .deskbrowser import DeskBrowser, TabShow

        buddy = holder.get("buddy")
        url = url.strip()
        if buddy is None or not buddy.linked or not re.match(r"(?i)https?://", url) or buddy.showing == "video":
            return ""
        if mascot.browser is None or not mascot.browser.alive or buddy.showing != "tab":
            mascot.browser = DeskBrowser(config.DESK_BROWSER_DIR)
            if buddy.play(TabShow(mascot.browser, cursor=mascot.deskdisplay.cursor)):
                mascot.browser = None
                return ""
        mascot.browser.open(url)
        emit("trick", "desk_tab")
        where = " (your cursor goes onto it past the edge of your screen)" if mascot.deskdisplay.area() else ""
        return f"opened {url} on the desk mascot's left screen{where}"

    def desk_video(path: str, sound: bool = True) -> str:
        from pathlib import Path

        from .deskshow import VIDEO_TYPES, VideoShow

        buddy = holder.get("buddy")
        p = Path(os.path.expandvars(os.path.expanduser(path.strip().strip('"'))))
        if not p.is_file():
            return f"no such video file: {path}"
        if p.suffix.lower() not in VIDEO_TYPES:
            return f"{p.name} isn't a video this can play ({', '.join(sorted(VIDEO_TYPES))})"
        if mascot.at_desk:
            return "you're on the desk mascot's screens right now; come back first"
        try:
            show = VideoShow(p, small=buddy.small, sound=sound)
        except Exception as exc:
            return f"couldn't open {p.name}: {exc}"
        why = buddy.play(show)
        return why or f"playing {p.name} on the desk mascot's screens" + (" (sound on the PC)" if sound else "")

    def ui_action(act: dict) -> str:
        """Her "app", "perch" and "desk" actions (from a worker thread): the window opens on the main thread."""
        if act.get("type") == "desk":
            return desk_action(act)
        if act.get("type") == "app":
            if not config.setting("let_open_app", True):
                return "not opened: the user turned that off in the settings"
            page = str(act.get("page") or "home").lower()
            page = page if page in dict(hubmod.PAGES) else "home"
            emit("hub", page)
            return f"JuniperAI is open on {page} (it didn't take the keyboard)"
        want = str(act.get("title") or "").lower().strip()
        if not want:
            return "no window title given"
        if mascot.housed:
            return "you're inside JuniperAI right now; you're back on the desktop when the user closes it"
        found = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def each(hwnd, _):
            if user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd) and hwnd not in mascot.own:
                buf = ctypes.create_unicode_buffer(512)
                user32.GetWindowTextW(hwnd, buf, 512)
                if want in buf.value.lower():
                    found.append((hwnd, buf.value))
            return True

        user32.EnumWindows(each, 0)
        if not found:
            return f"no open window with {want!r} in its title"
        for hwnd, title in found:
            p = mascot._platform(hwnd)
            if p and any(mascot._visible(hwnd, p[0] + (p[2] - p[0]) * k / 8, p[1]) for k in range(1, 8)):
                emit("perch", str(hwnd))
                return f"hopping onto {title!r}"
        return f"failed: {found[0][1]!r} is open, but its top edge is covered or off the screen, so there's nowhere to stand"

    mascot = Mascot(root, scale, {"listen": listen, "listening": toggle_listening, "phone": show_phone,
                                  "hub": lambda: hub.show(), "compact": lambda: show_compact_chat(),
                                  "type": show_type_box, "documents": documents_menu, "backups": backups_menu, "voice": show_voice,
                                  "gestures": toggle_gestures, "reset": reset, "quit": goodbye, "her_chrome": her_chrome,
                                  "performance": set_performance,
                                  "commentary": set_commentary, "drafts": set_drafts,
                                  "ambient": set_ambient, "own_time": set_own_time, "explore": explore, "window": lambda *a: window(*a), "projects": projects_menu, "changes": changes_menu, "abilities": show_abilities, "curious": lambda: show_page("What Juniper is curious about", lambda a: a.curiosity.page()),
                                  "together": lambda: show_page("What Juniper and you share", lambda a: a.together.page()),
                                  "notebook": notebook, "starts": set_starts, "quiet": set_quiet,
                                  "hush": lambda: (a := holder.get("a")) and a.hush(),
                                  "speak": lambda text: (a := holder.get("a")) is not None and a.chatter(text)})
    from . import hub as hubmod

    hub = hubmod.Hub(root, mascot, holder, box, {
        "listen": listen, "hush": lambda: (a := holder.get("a")) and a.hush(), "reset": reset, "listening": toggle_listening,
        "voice": show_voice, "gestures": toggle_gestures, "commentary": set_commentary, "drafts": set_drafts,
        "ambient": set_ambient, "own_time": set_own_time, "explore": explore, "notebook": notebook, "changes": changes_menu,
        "abilities": show_abilities, "quiet": set_quiet, "starts": set_starts, "performance": set_performance,
        "documents": documents_menu, "backups": backups_menu, "phone": show_phone, "quit": goodbye, "brain": set_brain,
        "window": lambda *a: window(*a)})
    if phone:
        phone.start()
    if config.DESK_MASCOT:
        from .deskbuddy import DeskBuddy

        def desk_state() -> dict:
            a = holder.get("a")
            listener = getattr(a, "listener", None)
            return {"astate": mascot.astate, "activity": mascot.activity,
                    "loud": mascot.loudness() if mascot.astate == "speaking" else None,
                    "x": None if mascot.at_desk else mascot.x / max(1, mascot.screen_wh[0]),
                    "you": getattr(listener, "you", None)}

        def desk_show_end(show) -> None:
            if show.kind == "visit":
                emit("desk_back", str(-show.exit_side))  # she left by its edge nearer the PC: in at that side
            elif show.kind == "tab" and mascot.browser is show.browser:
                mascot.browser = None

        from .deskdisplay import DeskDisplay

        mascot.deskdisplay = DeskDisplay()

        holder["buddy"] = mascot.desk = DeskBuddy(desk_state, get_assistant=lambda: holder.get("a"),
                                                  on_show_end=desk_show_end, cursor=mascot.deskdisplay.cursor)
        holder["buddy"].start()
    screen = ScreenWatcher(own_rects=lambda: [*mascot.own_rects, *(mascot.panels.rects() if mascot.panels else [])],
                           activity_log=config.ACTIVITY_LOG if config.LOG_ACTIVITY else None)
    mascot.screen = screen
    screen.start()

    def worker() -> None:
        emit("loading")
        try:
            a = Assistant(events=emit, screen=screen)
        except BrainError as exc:
            emit("error", str(exc))
            return
        except Exception as exc:
            log.exception("Assistant failed to start")
            emit("error", f"I couldn't start: {exc}")
            return
        holder["a"] = a
        emit("ready")
        try:
            a.run()
        except Exception as exc:
            log.exception("Assistant stopped")
            emit("error", f"Something broke: {exc}")
            return
        emit("quit")

    def poll() -> None:
        try:
            while True:
                kind, data = events.get_nowait()
                if kind == "quit":
                    root.after(2500, quit_app)
                elif kind == "upgrade":
                    upgrade()
                elif kind == "chat":  # a new line in the written chat; a question opens it so Yes and No can be seen
                    if data == "question":
                        hub.show("conversation", focus=False)
                    fill_chat()
                elif kind == "hub":  # she opened her app herself
                    hub.show(data, focus=False)
                elif kind == "pointer":  # her own pointer pressed something: show where
                    try:
                        if box.get("pointer") is None:
                            box["pointer"] = HerPointer(root, mascot.S)
                        box["pointer"].show(*map(int, str(data).split(",")))
                    except Exception:
                        log.exception("Couldn't show her pointer")
                elif kind == "wave":  # you waved at the webcam
                    mascot.waved()
                elif kind == "perch":
                    if not mascot.housed:
                        mascot.get_down()  # off a wall first, or the hop can't start
                    if not mascot.housed and mascot._jump_to(int(data)):
                        mascot._wake()
                    else:
                        log.info("Couldn't hop onto that window after all")
                elif kind == "ready":
                    mascot.ready = True
                    holder["a"].session.ready()
                    holder["a"].ask_ui = chat_ask
                    holder["a"].actions.ui = ui_action
                    if holder.get("buddy") is not None and config.DESK_TABS:  # her links: onto its left screen
                        holder["a"].actions.desk_tab = desk_tab
                    if holder.get("buddy") is not None:  # "play X on the desk mascot" and the rest, without Claude
                        holder["a"].local.desk = desk_action
                        holder["a"].local.desk_busy = lambda: holder["buddy"].showing
                    holder["a"].actions.pointer = lambda x, y: emit("pointer", f"{x},{y}")
                    mascot.gestures = holder["a"].gestures
                    holder["a"].gestures.on_wave = lambda: emit("wave")
                    mascot.library, mascot.heart = holder["a"].library, holder["a"].heart
                    from .panels import PanelView

                    mascot.panels = holder["a"].desk.view = PanelView(
                        root, mascot.sf, work_area, lambda text: holder["a"].typed(text), mascot.own)
                    mascot.room, mascot.loudness = holder["a"].room, holder["a"].speaker.loudness
                else:
                    if kind == "error":
                        hub.error = data
                    mascot.on_event(kind, data)
                    if b := holder.get("buddy"):
                        b.on_event(kind, data)
        except queue.Empty:
            pass
        if mascot.panels:
            mascot.panels.pump()
        if time.monotonic() < box.get("sync_at", 0):
            root.after(50, poll)
            return
        box["sync_at"] = time.monotonic() + 0.4
        if (a := holder.get("a")) and mascot.gestures_var.get() != a.gestures.enabled:
            mascot.gestures_var.set(a.gestures.enabled)  # keep the menu in step with voice commands
        if (a := holder.get("a")) and mascot.comment_var.get() != a.commentary:
            mascot.comment_var.set(a.commentary)
        if (a := holder.get("a")) and mascot.drafts_var.get() != a.drafting:
            mascot.drafts_var.set(a.drafting)
        if a and mascot.own_var.get() != a.studio.enabled:
            mascot.own_var.set(a.studio.enabled)
        if a:
            mascot.set_job("work" if a.working else "own time" if a.studio.busy() else "",
                           "desk" if a.working or not a.studio.busy() else a.studio.place())
            if mascot.panels and (front := mascot.panels.front) and not front.dying:
                p = front.p
                mascot.approach((p.at[0], p.at[1], p.at[0] + p.size[0], p.at[1] + p.size[1]), mascot.panels.noticed)
            if mascot.starts_var.get() != a.starts:
                mascot.starts_var.set(a.starts)
            if time.monotonic() > box.get("count_at", 0):
                box["count_at"] = time.monotonic() + 15
                mascot.books = len(a.studio.notes())
                mascot.quiet_var.set(bool(config.setting("quiet_hours", config.QUIET_HOURS)))
        root.after(50, poll)

    def shutting_down() -> None:
        """Windows is about to shut down or sign out: save, and don't stand in the way."""
        if a := holder.get("a"):
            a.heart.save(now=True)
            a.session.close()

    root.protocol("WM_SAVE_YOURSELF", shutting_down)
    threading.Thread(target=worker, name="assistant", daemon=True).start()
    root.after(50, poll)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
