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
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

from . import config, perf, voices
from .screen import idle_seconds
from .sprites import FEET, PT, H as SH, W as SW, build_frame
from . import stickers as _stickers
from PIL import ImageTk
from . import pixel32 as _pixel32
from . import camview
from .layered import LayeredWindow
from .rig import Rig

log = logging.getLogger("claude_voice.app")

KEY = "#FF00FE"  # transparent colour of the mascot window
FPS = config.FPS  # 60, or 30 in light mode
DT = 1 / FPS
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
    "video": ["Ooh.", "Whoa!", "Nice.", "Hehe.", "!", "Wait, what?"],
    "study": ["Hmm…", "Interesting.", "I see.", "Mm-hm."],
    "code": ["Hmm…", "Looks good.", "Ooh, code.", "Mm-hm."],
    "music": ["♪", "♫", "♪ ♫"],
}


# Things it thinks to itself now and then (speech bubble only, no tokens).
_MUSINGS = [
    "Do pixels dream? Asking for me.", "Hmm… what was I doing?", "I'm exactly eighteen pixels wide. Proud of it.",
    "I wonder what clouds feel like.", "*hums quietly*", "This is a nice window. Good view.",
    "If I had a snack, it'd be a byte.", "Somebody should invent a mascot hammock.", "Just vibing.",
    "I counted your tabs. I'm not telling.", "Fun fact: I never blink at the same time twice. Probably.",
    "Is it just me or is the taskbar warm today?", "I could organise your desktop… just saying.",
    "Life goal: find out what's behind the Start button.",
]
_BORED = ["Psst. Got anything for me to do?", "Bored… so bored…", "*sigh*", "Hello? Anyone?",
          "I'll just… stand here then.", "Want to hear a joke? Actually, never mind."]
_NIGHT = ["It's {t}. Sleep is a thing, you know.", "Still up? Night owl mode, huh.", "{t}… my pixels are drooping.",
          "Late night grind. Respect. Also, sleep."]
_PETTED = ["♥", "Hehe ♥", "Mmm…", "Purr…", "♥ ♥", "That's nice."]
_THROWN = ["Wheee!", "@_@", "Whoa, whoa…", "The room is spinning…"]
_ANNOYED = ["Hey! Stop throwing me!", "Rude.", "I'm not a stress ball!", "Okay, that's enough."]
_WELCOME = ["Oh, you're back!", "Welcome back!", "There you are!", "Missed you. A little."]
# How many rows each prop reaches above the head, so the speech bubble moves out of its way.
_PROP_ROOM = {"umbrella": 8, "balloon": 9, "kite": 11, "bubbles": 11, "bulb": 7, "partyhat": 5, "nightcap": 4,
              "headphones": 3, "bat": 6, "plane": 8, "poof": 2, "icecream": 3, "chai": 1}
_PROP_ACTS = ("chai", "icecream", "balloon", "bubbles", "yoyo", "cricket", "plane", "kite", "watering", "guitar",
              "camera", "umbrella")
_IDLE_ACTS = _PROP_ACTS + ("hum", "bounce", "spin", "sneeze", "exercise", "daydream", "lie", "dangle", "peekaboo",
              "sigh", "edgepeek", "trip", "dizzy", "sulk", "celebrate")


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
    win.title("Claude voice")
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


class Mascot:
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
        self.menu.add_command(label="Talk to me", command=actions["listen"])
        if "type" in actions:
            self.menu.add_command(label="Type to Claude…   Ctrl+Alt+C", command=actions["type"])
        self.menu.add_checkbutton(label="Listening for \"Claude\"", variable=self.listening_var,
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
        self.menu.add_checkbutton(label="Answer without \"Claude\"", variable=self.ambient_var,
                                  command=lambda: actions["ambient"](self.ambient_var.get()))
        self.drafts_var = tk.BooleanVar(value=bool(config.setting("drafts", True)))
        self.menu.add_checkbutton(label="Draft replies in my chats", variable=self.drafts_var,
                                  command=lambda: actions["drafts"](self.drafts_var.get()))
        self.menu.add_command(label="Dance!", command=lambda: self.trick("dance"))
        self.menu.add_command(label="Size…", command=self._size_dialog)
        if "voice" in actions:
            self.menu.add_command(label="Voice…", command=actions["voice"])
        self.size_win = None
        if "phone" in actions:
            self.menu.add_command(label="Connect phone…", command=actions["phone"])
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
        self.menu.add_command(label="Quit Claude Voice", command=actions["quit"])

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
        self.mode = "ground"  # ground, crouch (about to jump), air, held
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
        self.emotion, self.emotion_until = "neutral", 0.0  # Claude's mood while talking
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
        self.theater = False  # full-screen video: sit in the corner and watch
        self.jump_after_action = 0.0
        self.grab = None
        self.held_moved = False
        self.drag_v = (0.0, 0.0)
        self.placed = None
        self.frame = 0
        self.camera_shown = None  # the webcam picture on show
        self.ready = False  # assistant loaded
        self.phone_state: dict = {"astate": "idle", "activity": "idle", "kind": "", "app": "", "ready": False}
        winmm = getattr(ctypes.windll, "winmm", None)
        if winmm:
            winmm.timeBeginPeriod(1)  # 1 ms timer resolution: steady 60 fps
        if self.rig is not None:
            root.geometry(f"{self.w}x{self.h}+{int(self.x - self.w / 2)}+{int(self.y - FEET * self.S)}")
            root.update_idletasks()
            self.layer = LayeredWindow(user32.GetAncestor(root.winfo_id(), 2))
        self.next_frame = self.last_tick = time.perf_counter()
        self.busy_ms: list[float] = []  # work per frame and time between frames, for the log
        self.gaps_ms: list[float] = []
        self.root.after(1, self._tick)

    # -- assistant events -----------------------------------------------------
    def on_event(self, kind: str, data: str = "") -> None:
        now = time.monotonic()
        self.last_event = now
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
            self.astate = "thinking"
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
        elif kind == "trick":
            self.trick(data)
        elif kind == "error":
            self.astate = "idle"
            self.say("⚠ " + data, 10)

    def _feel(self, mood: str, now: float) -> None:
        """A new mood: react to it once with the body (a hop for excitement, a jolt for surprise)."""
        self.emotion = mood
        if mood in ("excited", "proud") and self.mode == "ground":
            self._hop(6)
        elif mood == "surprised":
            self.startle_until = now + 0.5
            self._hop(4)
        elif mood in ("happy", "playful"):
            self.blush_until = now + 2

    def trick(self, name: str) -> None:
        now = time.monotonic()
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
        self.grab = (e.x_root, e.y_root, e.x_root - self.x, e.y_root - self.y)
        self.drag_v = (0.0, 0.0)
        self.held_at = (self.x, self.y)
        self.held_moved = False

    def _drag(self, e) -> None:
        if not self.grab:
            return
        sx, sy, ox, oy = self.grab
        if not self.held_moved and math.hypot(e.x_root - sx, e.y_root - sy) < 5:
            return
        self.held_moved = True
        self.mode = "held"
        self.x, self.y = e.x_root - ox, e.y_root - oy
        self.platform = None

    def _release(self, e) -> None:
        self.last_touch = time.monotonic()
        if self.mode == "held":
            self.throws = [t for t in self.throws if self.last_touch - t < 40] + [self.last_touch]
            lim = 30 * self.sf
            self.vx = max(-lim, min(lim, self.drag_v[0]))
            self.vy = max(-lim, min(lim, self.drag_v[1]))
            self.mode = "air"
            self.jump_target = None
        elif self.grab:
            self.happy_until = time.monotonic() + 1.5
            self.blush_until = time.monotonic() + 2
            self.affection = min(1.0, self.affection + 0.05)
            self.say(random.choice(["Hi!", "Hehe", "♥", "Need anything?", "That tickles!", "Boop!", "Yes?"]), 2)
            self._hop(6)
        self.grab = None

    # -- main loop (60 fps, 30 in light mode) -------------------------------------------------------------
    def _tick(self) -> None:
        start = time.perf_counter()
        gap, self.last_tick = start - self.last_tick, start
        # timers wobble by a millisecond or two: move by even steps unless a frame was really late
        self.dt = DT if abs(gap - DT) < 0.005 else min(gap, 0.05)
        self.k = self.dt * 30
        try:
            self._step()
        except Exception:
            log.exception("Mascot step failed")
        self.next_frame += DT
        now = time.perf_counter()
        if now > self.next_frame + DT:  # late: carry on from here instead of rushing to catch up
            self.next_frame = now
        if len(self.gaps_ms) < 3600:
            self.gaps_ms.append(gap * 1000)
            self.busy_ms.append((now - start) * 1000)
            if len(self.gaps_ms) in (600, 3600):
                g, b = sorted(self.gaps_ms[60:]), sorted(self.busy_ms[60:])
                log.info("Animation running at %.1f fps (%.1f ms of work per frame, 99%% of frames within %.0f ms)",
                         1000 * len(g) / sum(g), b[len(b) // 2], g[int(len(g) * .99)])
        wait = max(1, round((self.next_frame - now) * 1000))
        self.root.after(100 if self.hidden else wait, self._tick)  # nothing to draw while it's hidden

    def _step(self) -> None:
        now = time.monotonic()
        self.frame += 1
        if self.frame % (FPS * 2) == 0:
            self.wa = work_area()
            self.root.attributes("-topmost", True)
            if self.bubble_shown:
                self.bubble.attributes("-topmost", True)
        if self.astate == "listening" and now > self.listen_until:
            self.astate = "idle"  # nobody said anything after "Claude"
        if self.screen and self.frame % (FPS // 10) == 0:
            self.scr = self.screen.snapshot() if self.watching_var.get() else None
            self._react_to_screen(now)
        cx, cy = cursor()
        if FPS == 30 or self.frame % 2:
            self._track_foreground()
        self.walked = 0.0
        if self.mode == "held":  # how fast it's being swung around, for throwing
            keep = 0.6 ** self.k
            self.drag_v = tuple(keep * v + (1 - keep) * (a - b) / self.k
                                for v, a, b in zip(self.drag_v, (self.x, self.y), self.held_at))
            self.held_at = (self.x, self.y)
        if not self.hidden:
            self._alive(now, cx, cy)
        if self.mode in ("ground", "crouch"):
            self._ground(now, cx, cy)
        elif self.mode == "air":
            self._air(now)
        self._render(now, cx, cy)
        self._place()
        if FPS == 30 or self.frame % 2:
            self._show_camera()
        if self.bubble_shown:
            if self.bubble_until is not None and now > self.bubble_until:
                self.bubble.withdraw()
                self.bubble_shown = False
            else:
                self._place_bubble()
        if self.frame % (FPS // 2) == 0:
            s = self.scr
            self.phone_state = {"astate": self.astate, "activity": self.activity, "kind": s.kind if s else "",
                                "app": _app_label(s.app) if s else "", "ready": self.ready}
        self.own_rects = [(int(self.x - self.w / 2), int(self.y - FEET * self.S - self.top_pad),
                           int(self.x + self.w / 2), int(self.y - FEET * self.S - self.top_pad + self.h))]
        if self.bubble_shown and self.bubble_pos:
            bx, by = self.bubble_pos
            self.own_rects.append((bx, by, bx + self.bubble.winfo_width(), by + self.bubble.winfo_height()))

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
                    self.happy_until, self.blush_until = now + 2.5, now + 4
                    if self.activity in ("sleep", "lie", "sulk"):
                        self._set_activity("idle", 2)
                    if not self.bubble_shown or (self.bubble_until or 0) < now + 1:
                        self.say(random.choice(_PETTED), 1.8)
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
        if self.frame % (FPS // 2):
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
                line = random.choice(_WELCOME)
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
                text = random.choice(_NIGHT).format(t=time.strftime("%I:%M").lstrip("0"))
                self._set_activity("yawn", 1.6)
            elif bored > 0.6 and random.random() < 0.6:
                text = random.choice(_BORED)
                self._set_activity(random.choice(["sigh", "sulk", "lie"]), random.uniform(5, 9))
            else:
                text = random.choice(_MUSINGS)
                if random.random() < 0.5:
                    self._set_activity("daydream", random.uniform(5, 8))
            if not self._speak(text):
                self.say(text, max(3.0, len(text) / 14))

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
            else:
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
                self.say(random.choice(["Uh oh… is that an error?", "Hmm, something failed?",
                                        f"I see “{s.mood_text}”. Want me to look?"]), 4)
            elif s.mood == "cheer":
                self.cheer_until = now + 2.5
                self.say(random.choice(["Yay!", "Nice!", "Woohoo!"]), 2.5)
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
            if self.plat_prev:
                self.x += p[0] - self.plat_prev[0]  # ride along when the window moves
            self.plat_prev = p
            self.y = p[1]
            lo, hi = p[0] + self.half, p[2] - self.half
        else:
            self.y = self.wa[3]
            lo, hi = self.wa[0] + self.half, self.wa[2] - self.half
        self.x = min(max(self.x, lo), hi)

        if self.jump_after_action and now > self.jump_after_action:
            self.jump_after_action = 0.0
            if self.last_fg != self.platform and self._jump_to(self.last_fg):
                return
        if self.astate != "idle":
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
                    if nxt == "edgepeek":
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
            self._set_activity("sleep", 90)
            self.say("z z z", None)
            return
        options = {"idle": 3, "walk": 3, "sit": 1.2, "chase": 0.8, "lookaround": 1.5, "tap": 1, "stretch": 0.6,
                   "hum": 1.0, "bounce": 0.6 * energy, "spin": 0.4 * energy, "sneeze": 0.15,
                   "exercise": 0.3 * energy, "daydream": 0.7, "dangle": 1.2, "lie": 0.2 + 0.8 * bored,
                   "sigh": 0.8 * bored, "sulk": 0.4 * bored, "celebrate": 0.15 * energy,
                   "yawn": 0.2 + (1 - energy)}
        hour = time.localtime().tm_hour
        for act, w in {"chai": 1.2 if 6 <= hour < 11 or 16 <= hour < 19 else 0.5, "icecream": 0.5,
                       "balloon": 0.5 * energy, "bubbles": 0.6, "yoyo": 0.6 * energy, "cricket": 0.7 * energy,
                       "plane": 0.5, "kite": 0.5 * energy, "watering": 0.4, "guitar": 0.6, "camera": 0.35,
                       "umbrella": 0.3}.items():
            options[act] = w
        cx, cy = cursor()
        if math.hypot(cx - self.x, cy - self.y) < 260 * self.sf:
            options["peekaboo"] = 0.6
        if self.platform is not None:
            options["edgepeek"] = 0.6
        if fg_ok and self.last_fg != self.platform:
            options["window"] = 2
        if self.platform is not None:
            options["down"] = 1.2
        choice = random.choices(list(options), weights=list(options.values()))[0]
        if choice == "window" and self._jump_to(self.last_fg):
            return
        if choice == "down":
            self._drop_down()
            return
        if choice in ("window", "down"):
            choice = "idle"
        if choice == "walk":
            self.target_x = random.uniform(lo, hi)
            if random.random() < 0.06 and abs(self.target_x - self.x) > 80 * self.sf:
                self.trip_at = now + random.uniform(0.4, 1.2)  # whoops
        if choice == "edgepeek":  # walk to the edge first, then peer over it
            self.target_x = lo if self.x - lo < hi - self.x else hi
            self.after_walk = "edgepeek"
            choice = "walk"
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
                                    "umbrella": random.uniform(5, 8)}[choice])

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
        self.x += self.vx * k
        self.y += self.vy * k + self.g * k * k / 2  # exact, so a jump lands the same at any frame rate
        self.vy += self.g * k
        if self.x < self.wa[0] + self.half or self.x > self.wa[2] - self.half:
            self.x = min(max(self.x, self.wa[0] + self.half), self.wa[2] - self.half)
            self.vx = -self.vx * 0.5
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

    def _land(self, hwnd, p, now: float) -> None:
        hard = self.vy > 14 * self.sf
        self.mode, self.vx, self.vy = "ground", 0.0, 0.0
        self.platform, self.plat_prev = hwnd, p
        self.y = p[1] if p else self.wa[3]
        self.jump_target = self.ignore = None
        self.land_t = now
        if hard:
            self.startle_until = now + 0.6
        if self.activity == "bounce" and self.hops_left > 0:
            return
        thrown = [t for t in self.throws if now - t < 3]
        if thrown and (hard or abs(self.drag_v[0]) > 12 * self.sf):
            self.throws = [t for t in self.throws if now - t < 40]
            if len(self.throws) >= 3:
                self.throws = []
                self.annoyed_until = now + 4
                self._set_activity("sulk", 4)
                self.say(random.choice(_ANNOYED), 2.5)
            else:
                self.dizzy_until = now + 2.2
                self._set_activity("dizzy", 2.2)
                self.say(random.choice(_THROWN), 2)
            return
        self._set_activity("idle", random.uniform(0.8, 2))

    # -- drawing -----------------------------------------------------------------
    def _gaze(self, now: float, cx: int, cy: int) -> tuple[int, int]:
        """Where the eyes point: the action on screen, the cursor, or a glance around."""
        target = None
        s = self.scr
        if self.activity in ("watch", "study", "peek") and s and s.focus:
            target = s.focus
        elif self.activity in ("watch", "study", "peek") and s and s.rect:
            r = s.rect
            target = ((r[0] + r[2]) // 2, (r[1] + r[3]) // 2)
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
        elif now - self.land_t < 0.14:
            f.update(body="squash", arms="out", bob=1)
        elif self.astate == "listening":
            f.update(eyes="wide", look=0, look_y=0, arms="out", bob=int(now * 3) % 2 if now % 2 < 0.7 else 0)
        elif self.astate == "thinking":
            f.update(eyes="up", arms="down", bob=int(now * 2.5) % 2, look=(-1, 0, 1, 0)[int(now * 1.2) % 4])
        elif self.astate == "speaking":
            if now > self.mouth_at:
                self.mouth_at = now + random.uniform(0.07, 0.16)
                self.mouth = random.choice(["open", "open", "small", "small", ""])
            gest = int(now / 1.4) % 5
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
            if beat % 8 == 7 and self.mode == "ground" and at % 0.25 < DT:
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
            self._mood_face(f, now, talking=self.astate == "speaking")
        # expressions on top of the pose
        if self.mode in ("ground",) and self.astate == "idle":
            if now < self.worried_until:
                f.update(eyes="wide", mouth="small", arms="shrug")
            elif now < self.cheer_until:
                f.update(eyes="happy", mouth="smile", arms=("up", "wave2")[int(now * 6) % 2])
            elif now < self.startle_until:
                f.update(eyes="wide", mouth="small")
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
            speed = self.drag_v[0] if self.mode == "held" else self.vx if self.mode == "air" else 0.0
            lean = max(-0.25, min(0.25, speed * 0.018 / self.sf)) + self.walked / self.k * 0.03 / self.sf
            self.rig.update(f, self.dt, 7 * self.dt if jog else self.walked / self.S, jog or bool(self.walked), lean)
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
                  "proud": "determined", "curious": "confused"}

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
        win.title("Claude size")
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
        if self.hidden:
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
        if pos != self.placed and not self.hidden:
            self.root.geometry(f"{self.w}x{self.h}+{pos[0]}+{pos[1]}")
            self.placed = pos

    def _place_bubble(self) -> None:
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
    tk.Label(win, text="1. On your phone, open Safari or Chrome and go to", bg=bg, fg=fg,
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
    root.title("Claude Voice")
    dpi = user32.GetDpiForSystem() if hasattr(user32, "GetDpiForSystem") else 96
    scale = scale_for(float(config.setting("mascot_size", config.MASCOT_SIZE)))
    events: queue.Queue[tuple[str, str]] = queue.Queue()
    holder: dict = {}

    def emit(kind: str, data: str = "") -> None:
        events.put((kind, data))

    def quit_app() -> None:
        a = holder.get("a")
        if a:
            a.stop()
            a.close()
        root.destroy()
        os._exit(0)

    def set_performance(mode: str) -> None:
        """Remember the mode and start again in it (the speech models are chosen at the start)."""
        config.save_setting("performance", mode)
        mascot.say("Restarting in the new mode, back in a moment.", 3)

        def again() -> None:
            # the new copy waits for this one to be gone: only one may run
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
                   "I'll wait for you to say Claude.", 3)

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
        """A small box near the mascot: type, Enter sends, Esc closes. Stays open for the next message."""
        if (w := box.get("win")) is not None and w.winfo_exists():
            w.deiconify()
            w.lift()
            w.focus_force()
            box["entry"].focus_set()
            return
        bg, fg, accent = "#14100d", "#f3e6dc", "#f0a37f"
        win = tk.Toplevel(root)
        win.title("Type to Claude")
        win.configure(bg=bg)
        win.attributes("-topmost", True)
        win.resizable(False, False)
        tk.Label(win, text="Type to Claude  (Enter sends, Esc closes)", bg=bg, fg="#a8988c",
                 font=("Segoe UI", 9)).pack(padx=10, pady=(8, 2), anchor="w")
        entry = tk.Entry(win, width=46, bg="#241c17", fg=fg, insertbackground=accent, relief="flat",
                         font=("Segoe UI", 11))
        entry.pack(padx=10, pady=(0, 10), ipady=5)

        def send(_e=None) -> None:
            text = entry.get().strip()
            if not text:
                return
            entry.delete(0, "end")
            if (a := holder.get("a")):
                a.typed(text)
            else:
                mascot.say("Still waking up, give me a few seconds.", 3)

        entry.bind("<Return>", send)
        win.bind("<Escape>", lambda e: win.withdraw())
        win.protocol("WM_DELETE_WINDOW", win.withdraw)
        win.update_idletasks()
        x = max(0, min(int(mascot.x) - win.winfo_width() // 2, root.winfo_screenwidth() - win.winfo_width()))
        y = max(0, int(mascot.y) - win.winfo_height() - int(mascot.S) * 30)
        win.geometry(f"+{x}+{y}")
        win.focus_force()
        entry.focus_set()
        box.update(win=win, entry=entry)

    def hotkey() -> None:
        """Ctrl+Alt+C anywhere opens the type box (a Windows hotkey, on its own thread)."""
        from ctypes import wintypes

        u32 = ctypes.windll.user32
        if not u32.RegisterHotKey(None, 1, 0x0002 | 0x0001 | 0x4000, ord("C")):  # ctrl, alt, no repeat
            log.warning("Ctrl+Alt+C is taken by another app; use the menu to type")
            return
        msg = wintypes.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:  # WM_HOTKEY
                root.after(0, show_type_box)

    threading.Thread(target=hotkey, name="type-hotkey", daemon=True).start()

    mascot = Mascot(root, scale, {"listen": listen, "listening": toggle_listening, "phone": show_phone,
                                  "type": show_type_box, "voice": show_voice,
                                  "gestures": toggle_gestures, "reset": reset, "quit": quit_app,
                                  "performance": set_performance,
                                  "commentary": set_commentary, "drafts": set_drafts,
                                  "ambient": set_ambient,
                                  "speak": lambda text: (a := holder.get("a")) is not None and a.chatter(text)})
    if phone:
        phone.start()
    screen = ScreenWatcher(own_rects=lambda: list(mascot.own_rects),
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
                    root.after(1500, quit_app)
                elif kind == "ready":
                    mascot.ready = True
                    mascot.gestures = holder["a"].gestures
                else:
                    mascot.on_event(kind, data)
        except queue.Empty:
            pass
        if (a := holder.get("a")) and mascot.gestures_var.get() != a.gestures.enabled:
            mascot.gestures_var.set(a.gestures.enabled)  # keep the menu in step with voice commands
        if (a := holder.get("a")) and mascot.comment_var.get() != a.commentary:
            mascot.comment_var.set(a.commentary)
        if (a := holder.get("a")) and mascot.drafts_var.get() != a.drafting:
            mascot.drafts_var.set(a.drafting)
        root.after(50, poll)

    threading.Thread(target=worker, name="assistant", daemon=True).start()
    root.after(50, poll)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
