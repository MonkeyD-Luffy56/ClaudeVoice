"""JuniperAI: the app window. Talk to her, see her, visit her room, read what she's thinking about, her projects,
what she remembers, what she used of your Claude plan, and the settings.

Everything here is drawn from the running assistant's own objects (chat, room, curiosity, ventures, memory, heart,
usage) and changes them only through their own methods. Nothing here asks Claude anything: opening a page, clicking
furniture or reading a project costs no tokens. While the window is open she lives in it (the desktop mascot steps
aside); close or minimise it and she's back on the desktop.
"""

from __future__ import annotations

import base64
import logging
import os
import re
import time
import tkinter as tk
import tkinter.font as tkfont
from datetime import date, datetime, timedelta

import cv2
import numpy as np

from . import config, room as roommod, usage
from .identity import NAME

log = logging.getLogger(__name__)
TITLE = "JuniperAI"  # also what screen.py uses to know the window is hers

BG, SIDE, CARD, CARD2, LINE = "#111015", "#16141c", "#1d1a25", "#25212f", "#2e2a3a"
TEXT, DIM, FAINT = "#ece8f3", "#a39cb3", "#6d6680"
VIOLET, VIOLET_SOFT, VIOLET_DEEP = "#9a7cf4", "#3b3060", "#251f3a"
ORANGE, ORANGE_SOFT = "#ee8a4a", "#4a2a1a"
GOOD, BAD = "#7fcf9a", "#e07a7a"
PAGES = [("home", "Home"), ("conversation", "Conversation"), ("room", "Her room"), ("thoughts", "Thoughts"),
         ("projects", "Projects"), ("memories", "Memories"), ("usage", "Activity & usage"), ("settings", "Settings")]
_SURE = {"established": ("established", GOOD), "likely": ("likely", VIOLET), "guess": ("a guess", ORANGE)}
_LIKES = re.compile(r"\b(likes?|loves?|enjoys?|prefers?|hates?|dislikes?|favou?rite|into|fan of|can't stand|wants?)\b", re.I)
_WHEN = re.compile(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow|birthday|anniversary|exam|trip|"
                   r"visit\w*|meeting|appointment|january|february|march|april|may|june|july|august|september|october|"
                   r"november|december|\d{1,2}(st|nd|rd|th)|\d{4})\b", re.I)


def _f(size: int, weight: str = "normal", slant: str = "roman") -> tuple:
    return ("Segoe UI", size, weight) if slant == "roman" else ("Segoe UI", size, weight, "italic")


def _k(n: float) -> str:
    return f"{n / 1e6:.2f}M" if n >= 1e6 else f"{n / 1e3:.1f}k" if n >= 1e3 else f"{n:.0f}"


def _ago(stamp: str) -> str:
    try:
        at = datetime.fromisoformat(str(stamp)[:19])
    except ValueError:
        return str(stamp)[:16]
    s = (datetime.now() - at).total_seconds()
    return "just now" if s < 90 else f"{s / 60:.0f} min ago" if s < 3600 else f"{s / 3600:.0f} h ago" if s < 86400 \
        else f"{s / 86400:.0f} days ago" if s < 86400 * 14 else f"{at:%d %b %Y}"


def composite(img: np.ndarray, bg: str) -> np.ndarray:
    """Premultiplied BGRA (as rig.py and room.py draw) laid on a colour: BGR."""
    b = np.array([int(bg[5:7], 16), int(bg[3:5], 16), int(bg[1:3], 16)], np.float32)
    a = img[..., 3:4].astype(np.float32) / 255
    return np.clip(img[..., :3].astype(np.float32) + b * (1 - a), 0, 255).astype(np.uint8)


def photo(img: np.ndarray, bg: str) -> tk.PhotoImage:
    """The same, as a Tk image."""
    ok, png = cv2.imencode(".png", composite(img, bg))
    return tk.PhotoImage(data=base64.b64encode(png.tobytes()).decode())


def rounded(c: tk.Canvas, x1, y1, x2, y2, r, **kw) -> int:
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r,
           x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


# -- small widgets ------------------------------------------------------------------------------------------------
class Card(tk.Canvas):
    """A rounded panel; put things in .body."""

    def __init__(self, parent, title: str = "", fill: str = CARD, pad: int = 16, radius: int = 14, accent: str = "") -> None:
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, bd=0, height=10)
        self.fill, self.pad, self.r, self.accent = fill, pad, radius, accent
        self.body = tk.Frame(self, bg=fill)
        self.win = self.create_window(pad, pad, window=self.body, anchor="nw")
        self.bind("<Configure>", self._layout)
        self.body.bind("<Configure>", self._fit)
        if title:
            tk.Label(self.body, text=title.upper(), bg=fill, fg=accent or DIM, font=_f(8, "bold"), anchor="w").pack(fill="x", pady=(0, 6))
        # until it's tall enough its content is outside the canvas, unmapped, and never reports a size: measure it
        # once what goes in it is in
        self.after(1, self._fit)

    def _fit(self, _e=None) -> None:
        if not self.winfo_exists():
            return
        h = self.body.winfo_reqheight() + 2 * self.pad
        if int(float(self["height"])) != h:
            self.configure(height=h)
        self._draw()

    def _layout(self, e) -> None:
        self.itemconfigure(self.win, width=max(10, e.width - 2 * self.pad))
        self._draw()
        self.after(1, self._fit)

    def _draw(self) -> None:
        self.delete("bg")
        w, h = self.winfo_width(), int(float(self["height"]))
        rounded(self, 1, 1, w - 1, h - 1, self.r, fill=self.fill, outline=LINE, tags="bg")
        if self.accent:
            self.create_line(self.r, 1.5, min(w - self.r, self.r + 46), 1.5, fill=self.accent, width=2, tags="bg")
        self.tag_lower("bg")


class Pill(tk.Canvas):
    """A rounded button."""

    def __init__(self, parent, text: str, command, kind: str = "plain", small: bool = False) -> None:
        self.font = tkfont.Font(font=_f(9 if small else 10, "bold" if kind != "plain" else "normal"))
        w, h = self.font.measure(text) + (22 if small else 30), 26 if small else 34
        super().__init__(parent, width=w, height=h, bg=parent["bg"], highlightthickness=0, bd=0, cursor="hand2")
        self.text, self.command, self.kind, self.on, self.hover = text, command, kind, False, False
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", lambda e: self._set(hover=False))
        self.bind("<Button-1>", lambda e: self.command and self.command())
        self._draw()

    def _set(self, hover=None, on=None) -> None:
        self.hover = self.hover if hover is None else hover
        self.on = self.on if on is None else on
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = int(self["width"]), int(self["height"])
        fill, fg, edge = {"accent": (ORANGE, "#1a0f08", ORANGE), "violet": (VIOLET_SOFT, TEXT, VIOLET),
                          "plain": (CARD2, TEXT, LINE)}[self.kind if not self.on else "violet"]
        if self.hover:
            fill = {"accent": "#f6a06a", "violet": "#4a3d78", "plain": "#302a3d"}[self.kind if not self.on else "violet"]
        rounded(self, 1, 1, w - 1, h - 1, h / 2, fill=fill, outline=edge)
        self.create_text(w / 2, h / 2, text=self.text, fill=fg, font=self.font)


class Toggle(tk.Canvas):
    """An on/off switch tied to a BooleanVar; command runs after it flips."""

    def __init__(self, parent, var: tk.BooleanVar, command=None) -> None:
        super().__init__(parent, width=42, height=24, bg=parent["bg"], highlightthickness=0, bd=0, cursor="hand2")
        self.var, self.command = var, command
        self.bind("<Button-1>", self._flip)
        self._trace = var.trace_add("write", lambda *a: self.winfo_exists() and self._draw())
        self.bind("<Destroy>", lambda e: self._untrace())
        self._draw()

    def _untrace(self) -> None:
        try:
            self.var.trace_remove("write", self._trace)
        except (tk.TclError, ValueError):
            pass

    def _flip(self, _e=None) -> None:
        self.var.set(not self.var.get())
        if self.command:
            self.command()

    def _draw(self) -> None:
        self.delete("all")
        on = bool(self.var.get())
        rounded(self, 1, 2, 41, 22, 10, fill=VIOLET if on else CARD2, outline=VIOLET if on else LINE)
        x = 30 if on else 12
        self.create_oval(x - 7, 5, x + 7, 19, fill=TEXT if on else DIM, outline="")


class Scroll(tk.Frame):
    """A vertically scrolling area (mouse wheel), with a slim indicator; put things in .inner."""

    def __init__(self, parent, bg: str = BG) -> None:
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.bar = tk.Canvas(self, width=6, bg=bg, highlightthickness=0, bd=0)
        self.bar.pack(side="right", fill="y", padx=(0, 2))
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self.win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: (self.canvas.configure(scrollregion=(0, 0, e.width, e.height)), self._show()))
        self.canvas.bind("<Configure>", lambda e: (self.canvas.itemconfigure(self.win, width=e.width), self._show()))
        self.canvas.configure(yscrollcommand=lambda *a: self._show())
        self.bind("<Enter>", lambda e: self.bind_all("<MouseWheel>", self._wheel))
        self.bind("<Leave>", lambda e: self.unbind_all("<MouseWheel>"))

    def _wheel(self, e) -> None:
        if self.inner.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-e.delta / 120) * 3, "units")

    def _show(self) -> None:
        self.bar.delete("all")
        top, bottom = self.canvas.yview()
        if bottom - top < 0.999:
            h = self.bar.winfo_height()
            rounded(self.bar, 1, top * h + 2, 5, bottom * h - 2, 3, fill=LINE, outline="")

    def top(self) -> None:
        self.canvas.yview_moveto(0)

    def clear(self) -> None:
        for w in self.inner.winfo_children():
            w.destroy()


def label(parent, text: str, size: int = 10, fg: str = TEXT, weight: str = "normal", wrap: int = 0, slant: str = "roman",
          **pack) -> tk.Label:
    w = tk.Label(parent, text=text, bg=parent["bg"], fg=fg, font=_f(size, weight, slant), anchor="w", justify="left",
                 wraplength=wrap)
    w.pack(fill="x", **pack) if pack.get("side") is None else w.pack(**pack)
    return w


def wrapping(widget: tk.Label, margin: int = 8) -> tk.Label:
    """Let a label wrap to its width as the window is resized."""
    widget.bind("<Configure>", lambda e: widget.configure(wraplength=max(80, e.width - margin)))
    return widget


def bar(parent, share: float, colour: str = VIOLET, width: int = 120, height: int = 6) -> tk.Canvas:
    c = tk.Canvas(parent, width=width, height=height, bg=parent["bg"], highlightthickness=0, bd=0)
    rounded(c, 0, 0, width, height, height / 2, fill=CARD2, outline="")
    if share > 0:
        rounded(c, 0, 0, max(height, width * min(1.0, share)), height, height / 2, fill=colour, outline="")
    return c


def chip(parent, text: str, fg: str = VIOLET, bg: str = VIOLET_DEEP) -> tk.Label:
    return tk.Label(parent, text=f" {text} ", bg=bg, fg=fg, font=_f(8, "bold"), padx=4, pady=1)


# -- the window ---------------------------------------------------------------------------------------------------
class Hub:
    def __init__(self, root: tk.Tk, mascot, holder: dict, box: dict, actions: dict) -> None:
        self.root, self.mascot, self.holder, self.box, self.actions = root, mascot, holder, box, actions
        self.win: tk.Toplevel | None = None
        self.page, self.pages, self.built, self.nav = "home", {}, {}, {}
        self.error = ""  # the assistant couldn't start or stopped
        self.sigs: dict[str, object] = {}
        self.avatar_img = self.room_img = None
        self.room_state = {"selected": "", "hit": {}, "key": None, "flash": "", "flash_until": 0.0, "made": None, "pieces": None}
        self.chat_state = {"shown": 0, "day": "", "live": None}
        self.picked = {"thoughts": "", "projects": ""}
        self.usage_days = 1

    @property
    def a(self):
        return self.holder.get("a")

    # -- open, close -----------------------------------------------------------------------
    def visible(self) -> bool:
        return self.win is not None and self.win.winfo_exists() and self.win.state() == "normal"

    def show(self, page: str = "", focus: bool = True) -> None:
        """Open the window (on a page). focus=False: in front, but leave the keyboard where it is."""
        if self.win is None or not self.win.winfo_exists():
            self._build()
        if page in dict(PAGES):
            self.go(page)
        self.win.deiconify()
        self.win.lift()
        if focus:
            self.win.focus_force()
        else:  # on top for a moment so it's seen, without taking the keyboard from what you're typing in
            self.win.attributes("-topmost", True)
            self.win.after(1500, lambda: self.win.winfo_exists() and self.win.attributes("-topmost", False))
        self._housing()

    def hide(self) -> None:
        if self.win is not None and self.win.winfo_exists():
            self.win.withdraw()
        self._housing()

    def _housing(self) -> None:
        """She's in the app while it's open and showing, on the desktop otherwise."""
        want = self.visible() and bool(config.setting("hub_house", True)) and self.mascot.rig is not None
        if want != self.mascot.housed:
            self.mascot.house(want)

    def _build(self) -> None:
        w = self.win = tk.Toplevel(self.root)
        w.title(TITLE)
        w.configure(bg=BG)
        w.geometry("1180x760")
        w.minsize(940, 620)
        try:
            w.iconbitmap(default=str(config.ROOT / "assets" / "icon.ico"))
        except tk.TclError:
            pass
        w.protocol("WM_DELETE_WINDOW", self.hide)
        w.bind("<Unmap>", lambda e: e.widget is w and w.after(50, self._housing))
        w.bind("<Map>", lambda e: e.widget is w and w.after(50, self._housing))
        w.update_idletasks()
        try:
            import ctypes

            hwnd = ctypes.windll.user32.GetParent(w.winfo_id())
            self.mascot.own.add(hwnd)  # she doesn't hop onto her own app or comment on it
            value = ctypes.c_int(1)  # dark title bar
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
        except Exception:
            pass
        side = tk.Frame(w, bg=SIDE, width=220)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        brand = tk.Frame(side, bg=SIDE)
        brand.pack(fill="x", padx=20, pady=(22, 26))
        dot = tk.Canvas(brand, width=14, height=14, bg=SIDE, highlightthickness=0)
        dot.create_oval(2, 2, 12, 12, fill=ORANGE, outline="")
        dot.pack(side="left", padx=(0, 8))
        tk.Label(brand, text="Juniper", bg=SIDE, fg=TEXT, font=_f(15, "bold")).pack(side="left")
        tk.Label(brand, text="AI", bg=SIDE, fg=VIOLET, font=_f(15, "bold")).pack(side="left")
        for key, name in PAGES:
            row = tk.Frame(side, bg=SIDE, cursor="hand2")
            row.pack(fill="x", padx=10, pady=1)
            mark = tk.Frame(row, bg=SIDE, width=3)
            mark.pack(side="left", fill="y")
            text = tk.Label(row, text=name, bg=SIDE, fg=DIM, font=_f(10), anchor="w", padx=14, pady=9, cursor="hand2")
            text.pack(side="left", fill="x", expand=True)
            for x in (row, text):
                x.bind("<Button-1>", lambda e, k=key: self.go(k))
                x.bind("<Enter>", lambda e, k=key: self._nav_hover(k, True))
                x.bind("<Leave>", lambda e, k=key: self._nav_hover(k, False))
            self.nav[key] = (row, mark, text)
        foot = tk.Frame(side, bg=SIDE)
        foot.pack(side="bottom", fill="x", padx=20, pady=16)
        self.status = tk.Label(foot, text="", bg=SIDE, fg=FAINT, font=_f(8), anchor="w", justify="left", wraplength=180)
        self.status.pack(fill="x")
        self.main = tk.Frame(w, bg=BG)
        self.main.pack(side="left", fill="both", expand=True)
        for key, _ in PAGES:
            self.pages[key] = tk.Frame(self.main, bg=BG)
        self.go(self.page)
        self._tick()

    def _nav_hover(self, key: str, on: bool) -> None:
        if key != self.page:
            row, mark, text = self.nav[key]
            for x in (row, text):
                x.configure(bg="#1d1a25" if on else SIDE)

    def go(self, page: str) -> None:
        self.page = page
        for key, (row, mark, text) in self.nav.items():
            sel = key == page
            for x in (row, text):
                x.configure(bg=VIOLET_DEEP if sel else SIDE)
            text.configure(fg=TEXT if sel else DIM, font=_f(10, "bold" if sel else "normal"))
            mark.configure(bg=ORANGE if sel else SIDE)
        for key, frame in self.pages.items():
            frame.pack_forget()
        frame = self.pages[page]
        frame.pack(fill="both", expand=True)
        if page not in self.built:
            getattr(self, f"_build_{page}")(frame)
            self.built[page] = True
        self.sigs.pop(page, None)
        self._refresh(page)

    # -- the clock ----------------------------------------------------------------------------
    def _tick(self) -> None:
        if self.win is None or not self.win.winfo_exists():
            return
        try:
            if self.visible():
                if self.page in ("home", "room"):
                    self._animate()
                now = time.monotonic()
                if now > getattr(self, "_next", 0):
                    self._next = now + (0.15 if self.page == "conversation" else 1.0)
                    self._refresh(self.page)
                    self._status()
        except Exception:
            log.exception("JuniperAI window update failed")
        self.win.after(66, self._tick)

    def _status(self) -> None:
        a = self.a
        if self.error:
            text = f"Not running: {self.error[:120]}"
        elif a is None:
            text = f"{NAME} is waking up…"
        else:
            text = f"Brain: {config.MODELS.get(config.MODEL, config.MODEL)}, {config.EFFORT or 'default'} effort"
        self.status.configure(text=text, fg=BAD if self.error else FAINT)

    def _refresh(self, page: str) -> None:
        if page in self.built:
            getattr(self, f"_fill_{page}")()

    def _changed(self, page: str, sig) -> bool:
        if page in self.sigs and self.sigs[page] == sig:
            return False
        self.sigs[page] = sig
        return True

    def _waiting(self, parent) -> bool:
        """A note instead of the page while the assistant isn't there."""
        if self.a is not None:
            return False
        label(parent, f"{NAME} isn't connected yet." if not self.error else f"{NAME} isn't running: {self.error}", 12, DIM,
              padx=30, pady=30)
        return True

    def _header(self, parent, title: str, sub: str = "") -> tk.Frame:
        head = tk.Frame(parent, bg=BG)
        head.pack(fill="x", padx=32, pady=(26, 14))
        label(head, title, 20, TEXT, "bold")
        if sub:
            wrapping(label(head, sub, 10, DIM, pady=(2, 0)))
        return head

    # -- her, drawn --------------------------------------------------------------------------
    def _activity(self) -> str:
        m, a = self.mascot, self.a
        if a is None:
            return "waking up"
        state = {"listening": "listening to you", "thinking": "thinking", "speaking": "talking", "acting": "doing something on the PC"}
        if m.astate in state:
            return state[m.astate]
        if a.working:
            return f"working on “{a.working}”"
        if a.studio.busy():
            return f"in her own time: {a.studio.kind or 'thinking'}"
        act = {"desk": "at her desk", "rest": "resting in her chair", "read": "reading", "gaze": "looking out of the window",
               "inspect": "inspecting something", "watering": "watering her plant", "sleep": "napping", "watch": "watching along",
               "walk": "wandering about", "idle": "here", "dance": "dancing", "study": "studying"}
        return act.get(m.activity, m.activity.replace("_", " "))

    def _animate(self) -> None:
        if not self.mascot.housed:
            return
        got = self.mascot.frame()
        if got is None:
            return
        img, feet = got
        if self.page == "home" and hasattr(self, "stage"):
            self._draw_stage(img, feet)
        elif self.page == "room" and hasattr(self, "room_canvas"):
            self._draw_room(her=(img, feet))

    def _draw_stage(self, img, feet) -> None:
        c = self.stage
        w, h = c.winfo_width(), c.winfo_height()
        if w < 50:
            return
        k = max(1, min(3, round((h * 0.55) / img.shape[0])))  # whole steps: her pixels stay crisp, and Tk does the scaling
        if (key := (id(img), k)) != getattr(self, "_stage_key", None):
            self._stage_key = key
            small = self._clear_photo(img)
            self.avatar_img = small.zoom(k) if k > 1 else small
            self._stage_feet = feet * k
        floor = h * 0.70
        c.delete("her")
        c.create_oval(w / 2 - 90, floor - 12, w / 2 + 90, floor + 12, fill=VIOLET_DEEP, outline="", tags="her")
        c.create_image(w / 2, floor - self._stage_feet + self.avatar_img.height(), image=self.avatar_img, anchor="s", tags="her")
        said, until = self.mascot.house_said
        if said and (until is None or time.monotonic() < until):
            c.create_text(w / 2, 34, text=said, fill=TEXT, font=_f(11), width=min(520, w - 60), anchor="n", tags="her")
        c.create_text(w / 2, floor + 34, text=NAME, fill=TEXT, font=_f(18, "bold"), tags="her")
        c.create_text(w / 2, floor + 62, text=self._activity(), fill=DIM, font=_f(10), tags="her")
        c.tag_raise("her")

    # -- Home ----------------------------------------------------------------------------------
    def _build_home(self, f) -> None:
        grid = tk.Frame(f, bg=BG)
        grid.pack(fill="both", expand=True, padx=24, pady=24)
        left = Card(grid, fill=CARD, pad=0, radius=18)
        left.pack(side="left", fill="both", expand=True, padx=(0, 16))
        left.unbind("<Configure>")
        left.body.unbind("<Configure>")
        left.bind("<Configure>", lambda e: (left.itemconfigure(left.win, width=e.width, height=e.height), left._draw()))
        self.stage = tk.Canvas(left.body, bg=CARD, highlightthickness=0, bd=0)
        self.stage.pack(fill="both", expand=True, padx=2, pady=2)
        self.home_buttons = tk.Frame(left.body, bg=CARD)
        self.home_buttons.pack(fill="x", pady=(0, 18))
        row = tk.Frame(self.home_buttons, bg=CARD)
        row.pack()
        Pill(row, "Talk to her", self.actions["listen"], "accent").pack(side="left", padx=4)
        Pill(row, "Write to her", lambda: self.go("conversation"), "violet").pack(side="left", padx=4)
        Pill(row, "Visit her room", lambda: self.go("room")).pack(side="left", padx=4)
        self.home_right = Scroll(grid)
        self.home_right.configure(width=400)
        self.home_right.pack(side="left", fill="y")
        self.home_right.pack_propagate(False)
        self.home_note = tk.Label(left.body, bg=CARD, fg=DIM, font=_f(9, slant="italic"), wraplength=420)

    def _fill_home(self) -> None:
        a = self.a
        if not self.mascot.housed:
            self.stage.delete("her")
            self.stage.create_text(max(200, self.stage.winfo_width()) / 2, 160, fill=DIM, font=_f(11), tags="her", width=380, text=(
                f"{NAME} is out on your desktop. Turn on “Show her inside JuniperAI while it's open” in Settings to have her here."
                if self.mascot.rig is not None else f"{NAME}'s look on this PC is drawn in her desktop window only."))
        if a is None:
            sig = ("none", self.error)
        else:
            items = a.chat.items[-4:]
            sig = (len(a.chat.items), [p.get("last") for p in a.ventures.all("active")], len(a.curiosity.items),
                   sum(len(i["known"]) for i in a.curiosity.items), self._activity(), tuple(n for n, *_ in a.heart.now()[:3]))
        if not self._changed("home", sig):
            return
        r = self.home_right
        r.clear()
        if self._waiting(r.inner):
            return
        feel = Card(r.inner, "How she is", accent=ORANGE)
        feel.pack(fill="x", pady=(0, 12))
        wrapping(label(feel.body, a.heart.today().capitalize() + ".", 11, TEXT))
        for name, level, why in a.heart.now()[:4]:
            line = tk.Frame(feel.body, bg=CARD)
            line.pack(fill="x", pady=(6, 0))
            tk.Label(line, text=name, bg=CARD, fg=TEXT, font=_f(9), width=12, anchor="w").pack(side="left")
            bar(line, level, ORANGE if name in ("joy", "excitement", "affection", "pride") else VIOLET, 110).pack(side="left", padx=6)
            if why:
                tk.Label(line, text=why[:60], bg=CARD, fg=FAINT, font=_f(8), anchor="w").pack(side="left", fill="x")
        now = Card(r.inner, "Right now")
        now.pack(fill="x", pady=(0, 12))
        wrapping(label(now.body, self._activity().capitalize() + ".", 10, TEXT))
        found = sorted(((k.get("at", ""), k, it) for it in a.curiosity.items for k in it["known"]), key=lambda x: x[0], reverse=True)[:4]
        disc = Card(r.inner, "Recent discoveries", accent=VIOLET)
        disc.pack(fill="x", pady=(0, 12))
        if not found:
            label(disc.body, "Nothing found out yet.", 9, DIM)
        for at, k, it in found:
            box = tk.Frame(disc.body, bg=CARD, cursor="hand2")
            box.pack(fill="x", pady=(0, 8))
            wrapping(label(box, k["text"], 9, TEXT))
            sure, colour = _SURE.get(k.get("sure"), ("likely", VIOLET))
            meta = tk.Frame(box, bg=CARD)
            meta.pack(fill="x")
            chip(meta, sure, colour).pack(side="left")
            tk.Label(meta, text=f"  {it['question'][:54]}… · {_ago(at)}", bg=CARD, fg=FAINT, font=_f(8)).pack(side="left")
            for x in (box, *box.winfo_children()):
                x.bind("<Button-1>", lambda e, q=it["question"]: (self.picked.__setitem__("thoughts", q), self.go("thoughts")))
        proj = Card(r.inner, "Her projects")
        proj.pack(fill="x", pady=(0, 12))
        active = a.ventures.all("active")
        if not active:
            label(proj.body, "No project on the go.", 9, DIM)
        for p in active:
            box = tk.Frame(proj.body, bg=CARD, cursor="hand2")
            box.pack(fill="x", pady=(0, 8))
            label(box, p["name"], 10, TEXT, "bold")
            if p.get("next"):
                wrapping(label(box, f"Next: {p['next']}", 9, DIM))
            for x in (box, *box.winfo_children()):
                x.bind("<Button-1>", lambda e, n=p["name"]: (self.picked.__setitem__("projects", n), self.go("projects")))
        talk = Card(r.inner, "Recent conversation")
        talk.pack(fill="x", pady=(0, 12))
        if not a.chat.items:
            label(talk.body, "Nothing written yet.", 9, DIM)
        for m in a.chat.items[-4:]:
            who = "You" if m["who"] == "you" else NAME
            label(talk.body, f"{who} · {m['at'][11:16]}", 8, ORANGE if m["who"] == "her" else DIM, "bold", pady=(4, 0))
            wrapping(label(talk.body, m["text"][:220], 9, TEXT))
        Pill(talk.body, "Open the conversation", lambda: self.go("conversation"), small=True).pack(anchor="w", pady=(8, 0))

    # -- Conversation ------------------------------------------------------------------------------
    def _build_conversation(self, f) -> None:
        head = self._header(f, "Conversation", f"Written or spoken, it's the same {NAME}. Enter sends.")
        controls = tk.Frame(head, bg=BG)
        controls.pack(fill="x", pady=(10, 0))
        self.mic = Pill(controls, "Talk now", self.actions["listen"], "accent", small=True)
        self.mic.pack(side="left", padx=(0, 6))
        Pill(controls, "Stop talking", lambda: self.actions["hush"](), small=True).pack(side="left", padx=(0, 6))
        Pill(controls, "New conversation", self.actions["reset"], small=True).pack(side="left", padx=(0, 14))
        for text, var, cmd in (("Listening for her name", self.mascot.listening_var, lambda: self.actions["listening"](self.mascot.listening_var.get())),):
            Toggle(controls, var, cmd).pack(side="left")
            tk.Label(controls, text=text, bg=BG, fg=DIM, font=_f(9)).pack(side="left", padx=(6, 14))
        self.aloud = tk.BooleanVar(value=bool(config.setting("chat_aloud", False)))
        Toggle(controls, self.aloud, lambda: config.save_setting("chat_aloud", self.aloud.get())).pack(side="left")
        tk.Label(controls, text="Say written replies aloud", bg=BG, fg=DIM, font=_f(9)).pack(side="left", padx=6)
        body = Card(f, fill=CARD, pad=4, radius=16)
        bottom = tk.Frame(f, bg=BG)
        bottom.pack(side="bottom", fill="x", padx=32, pady=(6, 22))
        body.pack(fill="both", expand=True, padx=32)
        body.unbind("<Configure>")
        body.body.unbind("<Configure>")
        body.bind("<Configure>", lambda e: (body.itemconfigure(body.win, width=e.width - 8, height=e.height - 8), body._draw()))
        self.text = tk.Text(body.body, bg=CARD, fg=TEXT, wrap="word", relief="flat", font=_f(11), padx=18, pady=14,
                            spacing1=2, spacing3=6, cursor="arrow", highlightthickness=0, bd=0, insertbackground=ORANGE)
        self.text.pack(fill="both", expand=True)
        self.text.bind("<MouseWheel>", lambda e: (self.text.yview_scroll(int(-e.delta / 120) * 3, "units"), "break")[1])
        t = self.text
        t.tag_configure("her", foreground=ORANGE, font=_f(10, "bold"))
        t.tag_configure("you", foreground=VIOLET, font=_f(10, "bold"))
        t.tag_configure("time", foreground=FAINT, font=_f(8))
        t.tag_configure("day", foreground=FAINT, font=_f(8, "bold"), justify="center", spacing1=12, spacing3=8)
        t.tag_configure("own", foreground=DIM, font=_f(10, slant="italic"))
        t.tag_configure("mine", lmargin1=60, lmargin2=60)
        t.tag_configure("live", foreground=DIM)
        self.chat_status = tk.Label(bottom, text="", bg=BG, fg=DIM, font=_f(9, slant="italic"), anchor="w")
        self.chat_status.pack(fill="x", pady=(0, 6))
        self.asks = tk.Frame(bottom, bg=BG)
        self.asks.pack(fill="x")
        line = Card(bottom, fill=CARD2, pad=6, radius=20)
        line.pack(fill="x")
        row = tk.Frame(line.body, bg=CARD2)
        row.pack(fill="x")
        self.entry = tk.Entry(row, bg=CARD2, fg=TEXT, insertbackground=ORANGE, relief="flat", font=_f(11), highlightthickness=0)
        self.entry.pack(side="left", fill="x", expand=True, padx=(10, 6), ipady=6)
        Pill(row, "Send", self._send, "accent", small=True).pack(side="right", padx=4)
        self.entry.bind("<Return>", self._send)
        self.entry.focus_set()

    def _send(self, _e=None) -> None:
        said = self.entry.get().strip()
        if not said:
            return
        if (a := self.a) is None:
            self.chat_status.configure(text=f"{NAME} isn't connected yet; give her a few seconds.", fg=BAD)
            return
        self.entry.delete(0, "end")
        self.chat_status.configure(text=f"{NAME} is writing…", fg=DIM)
        a.typed(said)

    def _fill_conversation(self) -> None:
        a, t, st = self.a, self.text, self.chat_state
        if a is None:
            if self._changed("conversation", "none"):
                t.configure(state="normal")
                t.delete("1.0", "end")
                t.insert("end", f"{NAME} isn't connected yet." if not self.error else f"{NAME} isn't running: {self.error}", "own")
                t.configure(state="disabled")
                st.update(shown=0, day="")
            return
        if self.sigs.get("conversation") == "none":
            t.configure(state="normal")
            t.delete("1.0", "end")
            self.sigs["conversation"] = None
        items, live = a.chat.items, a.chat.live
        ask = self.box.get("ask")
        if items and items[-1]["who"] == "you":
            self.box["ask"] = ask = None
        if (len(items), live, ask is not None) == (st["shown"], st["live"], st.get("asked")):
            self._chat_state_line()
            return
        at_end = t.yview()[1] > 0.98
        t.configure(state="normal")
        if st["shown"] > len(items):
            st.update(shown=0, day="")
            t.delete("1.0", "end")
        if (old := t.tag_ranges("live")):
            t.delete(old[0], old[-1])
        for m in items[st["shown"]:][-300:]:
            day = m["at"][:10]
            if day != st["day"]:
                st["day"] = day
                when = "Today" if day == str(date.today()) else f"{datetime.strptime(day, '%Y-%m-%d'):%A %d %B}"
                t.insert("end", f"{when}\n", "day")
            mine = m["who"] == "you"
            t.insert("end", "You  " if mine else f"{NAME}  ", ("you" if mine else "her", "mine" if mine else ""))
            t.insert("end", m["at"][11:16] + ("  · on her own" if m["kind"] in ("note", "glance") else "") + "\n",
                     ("time", "mine" if mine else ""))
            t.insert("end", m["text"] + "\n", ("own" if m["kind"] == "glance" else "", "mine" if mine else ""))
        if live:
            t.insert("end", f"{NAME}  ", ("her", "live"))
            t.insert("end", "writing…\n", ("time", "live"))
            t.insert("end", live + "\n", "live")
        t.configure(state="disabled")
        if at_end or len(items) != st["shown"]:
            t.see("end")
        st.update(shown=len(items), live=live, asked=ask is not None)
        if self.visible() and self.page == "conversation":
            a.chat.unread = 0
        for b in self.asks.winfo_children():
            b.destroy()
        if ask is not None:
            def answer(yes: bool) -> None:
                self.box["ask"] = None
                ask(yes)
                self.sigs.pop("conversation", None)
            label(self.asks, f"{NAME} is waiting for your answer:", 9, ORANGE, side="left", padx=(0, 8))
            Pill(self.asks, "Yes", lambda: answer(True), "accent", small=True).pack(side="left", padx=3, pady=4)
            Pill(self.asks, "No", lambda: answer(False), small=True).pack(side="left", padx=3, pady=4)
        self._chat_state_line()

    def _chat_state_line(self) -> None:
        a, m = self.a, self.mascot
        if a is None:
            return
        text = ""
        if a.chat.live:
            text = f"{NAME} is writing…"
        elif m.astate == "listening":
            text = "Listening…"
        elif m.astate == "thinking":
            text = "Thinking…"
        elif m.astate == "speaking":
            text = "Talking…"
        elif a.chat.items and a.chat.items[-1]["who"] == "you" and self.chat_status.cget("text").endswith("writing…"):
            text = f"{NAME} is writing…"
        self.chat_status.configure(text=text, fg=DIM)

    # -- Room -----------------------------------------------------------------------------------------
    def _build_room(self, f) -> None:
        self._header(f, "Her room", "Her corner of the desktop, the same furniture and the same room.json. Click a piece to look "
                                    "at it; what you change here changes there.")
        wrap = tk.Frame(f, bg=BG)
        wrap.pack(fill="both", expand=True, padx=32, pady=(0, 24))
        stage = Card(wrap, fill="#17141f", pad=0, radius=18)
        stage.pack(side="left", fill="both", expand=True, padx=(0, 16))
        stage.unbind("<Configure>")
        stage.body.unbind("<Configure>")
        stage.bind("<Configure>", lambda e: (stage.itemconfigure(stage.win, width=e.width - 4, height=e.height - 4), stage._draw()))
        stage.coords(stage.win, 2, 2)
        self.room_canvas = tk.Canvas(stage.body, bg="#17141f", highlightthickness=0, bd=0)
        self.room_canvas.pack(fill="both", expand=True)
        self.room_canvas.bind("<Button-1>", self._room_click)
        self.room_canvas.bind("<Motion>", self._room_hover)
        self.room_canvas.bind("<Configure>", lambda e: self._draw_room(force=True))
        self.room_side = Scroll(wrap)
        self.room_side.configure(width=340)
        self.room_side.pack(side="left", fill="y")
        self.room_side.pack_propagate(False)

    def _room(self):
        a = self.a
        return a.room if a is not None else None

    def _draw_room(self, her=None, force: bool = False) -> None:
        c, rm, st = self.room_canvas, self._room(), self.room_state
        w, h = c.winfo_width(), c.winfo_height()
        if rm is None or w < 60:
            if rm is None and force:
                c.delete("all")
                c.create_text(w / 2, h / 2, text=f"{NAME}'s room appears when she's connected.", fill=DIM, font=_f(11))
            return
        at, cells = rm.layout()
        s = max(3, min(int(w * 0.86 / cells), int(h * 0.62 / 18)))
        hour = datetime.now().hour
        key = (tuple(rm.pieces), rm.version, rm.side, s, min(self.mascot.books, 21), bool(self.mascot.job), hour, w, h, st["selected"])
        floor = int(h * 0.80)
        x0 = int((w - cells * s) / 2)
        if key != st["key"] or force:
            st["key"] = key
            c.delete("all")
            sky = "#1c2340" if hour >= 20 or hour < 5 else "#3a2a3f" if hour < 7 or hour >= 18 else "#24304a"
            c.create_rectangle(0, 0, w, floor, fill="#1a1724", outline="")
            c.create_rectangle(0, floor, w, h, fill="#221d2c", outline="")
            c.create_line(0, floor, w, floor, fill="#3a3348", width=2)
            for i in range(1, 7):  # floorboards
                c.create_line(0, floor + i * (h - floor) / 7, w, floor + i * (h - floor) / 7, fill="#262033")
            c.create_rectangle(x0 - 2 * s, floor - 22 * s, x0 + cells * s + 2 * s, floor, outline="#2a2438", width=1)
            c.create_text(18, 16, anchor="nw", fill=FAINT, font=_f(8), text=f"{'night' if sky == '#1c2340' else 'evening' if sky == '#3a2a3f' else 'day'} outside")
            img = rm.draw(s, self.mascot.books, bool(self.mascot.job), hour)
            self.room_img = photo(img, "#1a1724")
            c.create_image(x0, floor, image=self.room_img, anchor="sw", tags="room")
            st["hit"] = {}
            for p in rm.pieces:
                rows, *_ = rm.piece(p)
                px = x0 + at[p] * s
                top = floor - (len(rows) + roommod._WALL.get(p, 0)) * s
                bottom = floor - roommod._WALL.get(p, 0) * s
                st["hit"][p] = (px, top, px + len(rows[0]) * s, bottom)
            if (sel := st["selected"]) in st["hit"]:
                l, t, r, b = st["hit"][sel]
                c.create_rectangle(l - 6, t - 6, r + 6, b + 4, outline=ORANGE, width=2, dash=(4, 3))
                c.create_text((l + r) / 2, t - 16, text=sel, fill=ORANGE, font=_f(9, "bold"))
            st["s"], st["x0"], st["floor"], st["at"] = s, x0, floor, at
        c.delete("her")
        if her is not None and self.mascot.housed:
            img, feet = her
            k = s / self.mascot.S
            spot = self.mascot.house_spot if self.mascot.house_spot in at else ""
            if spot:
                rows, stand, seat, facing, use = rm.piece(spot)
                hx, lift = x0 + (at[spot] + stand) * s, seat * s if self.mascot.activity in ("rest", "sit", "sleep") else 0
            else:
                hx, lift = x0 + cells * s + 6 * s if rm.side == "left" else x0 - 6 * s, 0
                hx = min(max(hx, 40), w - 40)
            if (pk := (id(img), round(k, 3))) != getattr(self, "_room_her_key", None):
                self._room_her_key = pk
                big = cv2.resize(img, (max(1, int(img.shape[1] * k)), max(1, int(img.shape[0] * k))), interpolation=cv2.INTER_AREA)
                self._room_her = self._clear_photo(big)
                self._room_feet = feet * k
            c.create_image(hx, st["floor"] - lift - self._room_feet + self._room_her.height(), image=self._room_her, anchor="s", tags="her")
            said, until = self.mascot.house_said
            if said and (until is None or time.monotonic() < until):
                c.create_text(hx, st["floor"] - lift - self._room_feet - 14, text=said, fill=TEXT, font=_f(10), width=300, anchor="s", tags="her")
        elif not self.mascot.housed:
            c.create_text(w / 2, 30, text=f"{NAME} is out on your desktop" + (" in her corner." if self.mascot.in_room else "."),
                          fill=DIM, font=_f(9), tags="her")
        if st["flash"] and time.monotonic() < st["flash_until"]:
            c.create_text(w / 2, h - 18, text=st["flash"], fill=ORANGE, font=_f(10, "bold"), tags="her")

    def _clear_photo(self, img: np.ndarray) -> tk.PhotoImage:
        """Her picture with real transparency (a PNG with alpha), so the room shows around her."""
        a = img[..., 3:4].astype(np.float32)
        rgb = np.where(a > 0, img[..., :3].astype(np.float32) * 255 / np.maximum(a, 1), 0)
        out = np.dstack([np.clip(rgb, 0, 255).astype(np.uint8), img[..., 3]])
        ok, png = cv2.imencode(".png", out)
        return tk.PhotoImage(data=base64.b64encode(png.tobytes()).decode())

    def _room_piece_at(self, x, y) -> str:
        for p, (l, t, r, b) in self.room_state["hit"].items():
            if l - 4 <= x <= r + 4 and t - 4 <= y <= b + 4:
                return p
        return ""

    def _room_hover(self, e) -> None:
        self.room_canvas.configure(cursor="hand2" if self._room_piece_at(e.x, e.y) else "")

    def _room_click(self, e) -> None:
        p = self._room_piece_at(e.x, e.y)
        self.room_state["selected"] = p
        self.room_state["key"] = None
        self.sigs.pop("room", None)
        self._fill_room()

    def _fill_room(self) -> None:
        rm, st = self._room(), self.room_state
        if rm is not None:
            made, pieces = set(rm.made), tuple(rm.pieces)
            if st["made"] is not None and made - st["made"]:
                st.update(flash=f"She made something new: {', '.join(made - st['made'])}", flash_until=time.monotonic() + 8)
            elif st["pieces"] is not None and pieces != st["pieces"] and not st.get("ours"):
                st.update(flash="She rearranged her room.", flash_until=time.monotonic() + 6)
            st.update(made=made, pieces=pieces, ours=False)
        self._draw_room()
        a = self.a
        sig = None if rm is None else (tuple(rm.pieces), rm.side, rm.version, st["selected"], self.mascot.books, bool(self.mascot.job),
                                       self.mascot.house_spot, self.mascot.housed, datetime.now().hour)
        if not self._changed("room", sig):
            return
        side = self.room_side
        side.clear()
        if self._waiting(side.inner):
            return
        sel = st["selected"] if st["selected"] in rm.pieces else ""
        if not sel:
            card = Card(side.inner, "In her room", accent=ORANGE)
            card.pack(fill="x", pady=(0, 12))
            wrapping(label(card.body, f"{len(rm.pieces)} of 6 places used, in the {rm.side} corner of the taskbar. "
                                      "Click a piece to look at it, send her there, or move it.", 9, DIM))
            for p in rm.pieces:
                Pill(card.body, p, lambda p=p: (st.__setitem__("selected", p), st.__setitem__("key", None),
                                                 self.sigs.pop("room", None), self._fill_room()), small=True).pack(anchor="w", pady=2)
            corner = Card(side.inner, "Which corner")
            corner.pack(fill="x", pady=(0, 12))
            row = tk.Frame(corner.body, bg=CARD)
            row.pack(fill="x")
            for where in ("left", "right"):
                b = Pill(row, where.capitalize(), lambda w=where: self._arrange(side=w), small=True)
                b._set(on=rm.side == where)
                b.pack(side="left", padx=(0, 6))
        else:
            self._piece_card(side.inner, rm, sel)
        spare = [p for p in [*roommod.PIECES, *rm.made] if p not in rm.pieces]
        if spare:
            card = Card(side.inner, "Put away" if len(rm.pieces) >= 6 else "Bring out")
            card.pack(fill="x", pady=(0, 12))
            if len(rm.pieces) >= 6:
                wrapping(label(card.body, "The room is full (six pieces). Put one away to bring another out.", 9, DIM))
            for p in spare:
                b = Pill(card.body, f"+ {p}" + ("  (hers)" if p in rm.made else ""), lambda p=p: self._arrange(pieces=[p, *rm.pieces]), small=True)
                b.pack(anchor="w", pady=2)
        if rm.made:
            card = Card(side.inner, "Pieces she designed", accent=VIOLET)
            card.pack(fill="x", pady=(0, 12))
            for name, d in rm.made.items():
                wrapping(label(card.body, f"{name}: used to {d.get('use', 'inspect')}", 9, TEXT))

    def _piece_card(self, parent, rm, p: str) -> None:
        rows, stand, seat, facing, use = rm.piece(p)
        card = Card(parent, p, accent=ORANGE)
        card.pack(fill="x", pady=(0, 12))
        what = {"rest": "Where she sits and rests.", "desk": "Her desk: the screen is lit only while she's really working.",
                "read": "Her shelf: one book for every note in her notebook.", "water": "Her plant; she waters it.",
                "gaze": "She looks out from here.", "inspect": "Something she likes to look at closely.", "idle": "It lights the room."}
        wrapping(label(card.body, what.get(use, ""), 10, TEXT))
        facts = []
        if p == "shelf":
            facts.append(f"{self.mascot.books} book{'s' if self.mascot.books != 1 else ''} now ({min(self.mascot.books, 21)} fit)")
        if p == "desk":
            facts.append("lit: she's working" if self.mascot.job else "dark: no work going on")
        if p == "window":
            hour = datetime.now().hour
            facts.append("night outside" if hour >= 20 or hour < 5 else "dusk outside" if hour < 7 or hour >= 18 else "daylight outside")
        if p == "lamp":
            facts.append("on (evening)" if datetime.now().hour >= 18 or datetime.now().hour < 6 else "off (daytime)")
        if p in rm.made:
            facts.append("she designed this herself")
        a = self.a
        if a is not None:
            visits = int((a.heart.data.get("places") or {}).get(p, 0) or 0)
            if visits:
                facts.append(f"she's spent time here {visits} time{'s' if visits != 1 else ''}")
        for fact in filter(None, facts):
            label(card.body, f"• {fact}", 9, DIM, pady=(2, 0))
        row = tk.Frame(card.body, bg=CARD)
        row.pack(fill="x", pady=(12, 0))
        if p != "desk":
            Pill(row, "Ask her to go there", lambda: self._send_her(p), "accent", small=True).pack(side="left", padx=(0, 6))
        i = rm.pieces.index(p)
        row2 = tk.Frame(card.body, bg=CARD)
        row2.pack(fill="x", pady=(8, 0))
        if i > 0:
            Pill(row2, "← Move left", lambda: self._move(p, -1), small=True).pack(side="left", padx=(0, 6))
        if i < len(rm.pieces) - 1:
            Pill(row2, "Move right →", lambda: self._move(p, 1), small=True).pack(side="left", padx=(0, 6))
        if p not in ("chair", "desk"):
            Pill(card.body, "Put it away", lambda: self._arrange(pieces=[x for x in rm.pieces if x != p]), small=True).pack(anchor="w", pady=(8, 0))
        Pill(card.body, "Back to the room", lambda: (self.room_state.__setitem__("selected", ""), self.room_state.__setitem__("key", None),
                                                    self.sigs.pop("room", None), self._fill_room()), small=True).pack(anchor="w", pady=(8, 0))

    def _send_her(self, piece: str) -> None:
        m = self.mascot
        ok = m.house_use(piece) if m.housed else m._visit(piece)
        self.room_state.update(flash=f"{NAME} is going to the {piece}." if ok else f"{NAME} can't get to the {piece} right now.",
                               flash_until=time.monotonic() + 4)
        self.sigs.pop("room", None)

    def _move(self, p: str, by: int) -> None:
        rm = self._room()
        pieces = list(rm.pieces)
        i = pieces.index(p)
        pieces[i], pieces[i + by] = pieces[i + by], pieces[i]
        self._arrange(pieces=pieces)

    def _arrange(self, **want) -> None:
        rm = self._room()
        if rm is None:
            return
        self.room_state["ours"] = True
        if rm.arrange(want):
            self.room_state.update(key=None, flash="Moved. Her corner on the desktop has changed too.", flash_until=time.monotonic() + 4,
                                   pieces=tuple(rm.pieces))
            if (a := self.a) is not None:
                a.identity.record("room changed", f"The user rearranged your room: {', '.join(rm.pieces)} on the {rm.side}")
        self.sigs.pop("room", None)
        self._fill_room()

    # -- Thoughts (curiosity) ------------------------------------------------------------------------
    def _two_panes(self, f, title: str, sub: str):
        self._header(f, title, sub)
        wrap = tk.Frame(f, bg=BG)
        wrap.pack(fill="both", expand=True, padx=32, pady=(0, 24))
        left = Scroll(wrap)
        left.configure(width=360)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        right = Scroll(wrap)
        right.pack(side="left", fill="both", expand=True, padx=(16, 0))
        return left, right

    def _build_thoughts(self, f) -> None:
        self.th_left, self.th_right = self._two_panes(f, "What she's thinking about",
                                                      "Her own questions and investigations, as she keeps them. Click one to see inside it.")

    def _fill_thoughts(self) -> None:
        a = self.a
        sig = None if a is None else (self.picked["thoughts"], [(i["question"], i["status"], i["last"], len(i["known"]), i["hypothesis"],
                                                                 len(i.get("talks", []))) for i in a.curiosity.items])
        if not self._changed("thoughts", sig):
            return
        L, R = self.th_left, self.th_right
        L.clear()
        R.clear()
        if self._waiting(L.inner):
            return
        items = a.curiosity.items
        order = {"open": 0, "resting": 1, "answered": 2}
        groups = sorted(items, key=lambda i: (order.get(i["status"], 3), -float(i.get("interest") or 0)))
        if not self.picked["thoughts"] and groups:
            self.picked["thoughts"] = groups[0]["question"]
        last = None
        for it in groups:
            if it["status"] != last:
                last = it["status"]
                label(L.inner, {"open": "Open questions", "resting": "Resting for now", "answered": "Answered"}.get(last, last).upper(),
                      8, DIM, "bold", pady=(12, 6))
            sel = it["question"] == self.picked["thoughts"]
            card = Card(L.inner, fill=VIOLET_DEEP if sel else CARD, pad=12, radius=12)
            card.pack(fill="x", pady=(0, 6))
            wrapping(label(card.body, it["question"], 10, TEXT, "bold" if sel else "normal"))
            meta = tk.Frame(card.body, bg=card.fill)
            meta.pack(fill="x", pady=(4, 0))
            bar(meta, float(it.get("interest") or 0), ORANGE, 70, 5).pack(side="left", pady=4)
            tk.Label(meta, text=f"  {it['sessions']} session{'s' if it['sessions'] != 1 else ''}"
                                + (f" · {_ago(it['last'])}" if it.get("last") else ""), bg=card.fill, fg=FAINT, font=_f(8)).pack(side="left")
            for x in (card, card.body, *card.body.winfo_children(), *meta.winfo_children()):
                x.bind("<Button-1>", lambda e, q=it["question"]: (self.picked.__setitem__("thoughts", q), self.sigs.pop("thoughts", None),
                                                                  self._fill_thoughts()))
                x.configure(cursor="hand2")
        if not items:
            label(L.inner, "No questions yet.", 10, DIM)
        it = a.curiosity.find(self.picked["thoughts"]) if self.picked["thoughts"] else None
        if it is None:
            return
        head = Card(R.inner, it["kind"], accent=ORANGE)
        head.pack(fill="x", pady=(0, 12))
        wrapping(label(head.body, it["question"], 15, TEXT, "bold"))
        meta = tk.Frame(head.body, bg=CARD)
        meta.pack(fill="x", pady=(8, 0))
        chip(meta, it["status"], GOOD if it["status"] == "answered" else ORANGE if it["status"] == "open" else DIM).pack(side="left")
        if it.get("subject"):
            chip(meta, it["subject"], VIOLET).pack(side="left", padx=6)
        tk.Label(meta, text=f"interest {float(it.get('interest') or 0):.0%} · since {_ago(it.get('since', ''))}"
                            + (f" · from {it['source']}" if it.get("source") else ""), bg=CARD, fg=FAINT, font=_f(8)).pack(side="left", padx=6)
        if it.get("why"):
            wrapping(label(head.body, f"Why she wonders: {it['why']}", 9, DIM, pady=(8, 0)))
        if it.get("hypothesis"):
            card = Card(R.inner, "Her current hypothesis", accent=VIOLET)
            card.pack(fill="x", pady=(0, 12))
            wrapping(label(card.body, it["hypothesis"], 11, TEXT))
        card = Card(R.inner, "What she found out")
        card.pack(fill="x", pady=(0, 12))
        if not it["known"]:
            label(card.body, "Nothing yet.", 9, DIM)
        for k in reversed(it["known"]):
            row = tk.Frame(card.body, bg=CARD)
            row.pack(fill="x", pady=(0, 8))
            sure, colour = _SURE.get(k.get("sure"), ("likely", VIOLET))
            chip(row, sure, colour).pack(anchor="w")
            wrapping(label(row, k["text"], 10, TEXT, pady=(3, 0)))
            label(row, _ago(k.get("at", "")) + (" · in conversation" if k.get("from") == "conversation" else ""), 8, FAINT)
        if it["rejected"]:
            card = Card(R.inner, "Explanations she rejected")
            card.pack(fill="x", pady=(0, 12))
            for r in reversed(it["rejected"]):
                wrapping(label(card.body, f"✕ {r['text']}", 10, DIM))
                if r.get("why"):
                    wrapping(label(card.body, f"because {r['why']}", 9, FAINT, pady=(0, 8)))
        if it["open"] or it.get("next"):
            card = Card(R.inner, "Still open, and next")
            card.pack(fill="x", pady=(0, 12))
            for q in it["open"]:
                wrapping(label(card.body, f"? {q}", 10, TEXT, pady=(0, 4)))
            if it.get("next"):
                wrapping(label(card.body, f"Next step: {it['next']}", 10, ORANGE, pady=(6, 0)))
        if it.get("talks"):
            card = Card(R.inner, "When you talked about it")
            card.pack(fill="x", pady=(0, 12))
            for tk_ in reversed(it["talks"]):
                if tk_.get("they"):
                    wrapping(label(card.body, f"You: {tk_['they']}", 9, TEXT))
                if tk_.get("now"):
                    wrapping(label(card.body, f"She moved to: {tk_['now']}" + (f" (was: {tk_['was']})" if tk_.get("was") else ""), 9, VIOLET))
                if tk_.get("because"):
                    wrapping(label(card.body, f"because {tk_['because']}", 8, FAINT))
                label(card.body, _ago(tk_.get("at", "")), 8, FAINT, pady=(0, 8))
        if it.get("notes"):
            card = Card(R.inner, "Her notes on it")
            card.pack(fill="x", pady=(0, 12))
            for n in it["notes"]:
                wrapping(label(card.body, f"• {n}", 9, DIM))

    # -- Projects -------------------------------------------------------------------------------------
    def _build_projects(self, f) -> None:
        self.pr_left, self.pr_right = self._two_panes(f, "Her projects", "Things she does for herself, kept in her workshop. "
                                                                          "Click one for its history and files.")

    def _fill_projects(self) -> None:
        a = self.a
        sig = None if a is None else (self.picked["projects"], [(p["name"], p["status"], p.get("last"), len(p["progress"]))
                                                                for p in a.ventures.all()])
        if not self._changed("projects", sig):
            return
        L, R = self.pr_left, self.pr_right
        L.clear()
        R.clear()
        if self._waiting(L.inner):
            return
        order = {"active": 0, "resting": 1, "finished": 2, "dropped": 3}
        allp = sorted(a.ventures.all(), key=lambda p: (order.get(p["status"], 4), p.get("last") or p.get("since") or ""), reverse=False)
        if not self.picked["projects"] and allp:
            self.picked["projects"] = allp[0]["name"]
        last = None
        for p in allp:
            if p["status"] != last:
                last = p["status"]
                label(L.inner, {"active": "Active", "resting": "Resting", "finished": "Finished", "dropped": "Dropped"}.get(last, last).upper(),
                      8, DIM, "bold", pady=(12, 6))
            sel = p["name"] == self.picked["projects"]
            card = Card(L.inner, fill=VIOLET_DEEP if sel else CARD, pad=12, radius=12)
            card.pack(fill="x", pady=(0, 6))
            label(card.body, p["name"], 10, TEXT, "bold" if sel else "normal")
            label(card.body, f"{p['kind']} · {p['sessions']} session{'s' if p['sessions'] != 1 else ''}"
                             + (f" · {_ago(p['last'])}" if p.get("last") else ""), 8, FAINT)
            for x in (card, card.body, *card.body.winfo_children()):
                x.bind("<Button-1>", lambda e, n=p["name"]: (self.picked.__setitem__("projects", n), self.sigs.pop("projects", None),
                                                             self._fill_projects()))
                x.configure(cursor="hand2")
        if not allp:
            label(L.inner, "She hasn't started a project yet.", 10, DIM)
        p = a.ventures.find(self.picked["projects"]) if self.picked["projects"] else None
        if p is None:
            return
        head = Card(R.inner, p["kind"], accent=ORANGE)
        head.pack(fill="x", pady=(0, 12))
        label(head.body, p["name"], 15, TEXT, "bold")
        meta = tk.Frame(head.body, bg=CARD)
        meta.pack(fill="x", pady=(6, 0))
        chip(meta, p["status"], ORANGE if p["status"] == "active" else GOOD if p["status"] == "finished" else DIM).pack(side="left")
        tk.Label(meta, text=f"interest {float(p.get('interest') or 0):.0%} · since {_ago(p.get('since', ''))}"
                            + (" · cut off last time" if p.get("cut_off") else ""), bg=CARD, fg=FAINT, font=_f(8)).pack(side="left", padx=6)
        wrapping(label(head.body, f"Goal: {p['goal']}", 10, TEXT, pady=(10, 0)))
        if p.get("why"):
            wrapping(label(head.body, f"Why: {p['why']}", 9, DIM, pady=(4, 0)))
        if p.get("next"):
            wrapping(label(head.body, f"Next: {p['next']}", 10, ORANGE, pady=(6, 0)))
        if p["progress"]:
            card = Card(R.inner, "History")
            card.pack(fill="x", pady=(0, 12))
            for step in reversed(p["progress"][-15:]):
                label(card.body, _ago(step.get("at", "")), 8, FAINT, pady=(4, 0))
                wrapping(label(card.body, step.get("what", ""), 9, TEXT))
        folder = a.ventures.folder(p)
        card = Card(R.inner, "Her files")
        card.pack(fill="x", pady=(0, 12))
        files = sorted((x for x in folder.rglob("*") if x.is_file()), key=lambda x: -x.stat().st_mtime)[:20] if folder.exists() else []
        if not files:
            label(card.body, "No files yet.", 9, DIM)
        for x in files:
            row = tk.Frame(card.body, bg=CARD, cursor="hand2")
            row.pack(fill="x", pady=1)
            tk.Label(row, text=str(x.relative_to(folder)), bg=CARD, fg=VIOLET, font=_f(9, "underline"), cursor="hand2", anchor="w").pack(side="left")
            tk.Label(row, text=f"  {x.stat().st_size / 1024:.1f} KB", bg=CARD, fg=FAINT, font=_f(8)).pack(side="left")
            for w in (row, *row.winfo_children()):
                w.bind("<Button-1>", lambda e, x=x: self._read_file(x))
        if folder.exists():
            Pill(card.body, "Open the folder", lambda: os.startfile(folder), small=True).pack(anchor="w", pady=(8, 0))

    def _read_file(self, path) -> None:
        """Her file, shown as text here: nothing in it is run or opened in another program."""
        top = tk.Toplevel(self.win)
        top.title(f"{path.name} — {TITLE}")
        top.configure(bg=BG)
        top.geometry("760x620")
        text = tk.Text(top, bg=CARD, fg=TEXT, wrap="word", relief="flat", font=("Consolas", 10), padx=16, pady=12, highlightthickness=0)
        text.pack(fill="both", expand=True, padx=12, pady=12)
        try:
            raw = path.read_bytes()[:200_000]
            body = raw.decode("utf-8") if b"\0" not in raw[:4096] else f"({path.suffix or 'binary'} file, {len(raw):,} bytes: not text)"
        except (OSError, UnicodeDecodeError) as exc:
            body = f"Couldn't show it as text: {exc}"
        text.insert("end", body)
        text.configure(state="disabled")

    # -- Memories ---------------------------------------------------------------------------------------
    def _build_memories(self, f) -> None:
        head = self._header(f, "What she remembers", "Read from her own memory (memory.db), what you share (together.json) and what "
                                                     "she's fond of (heart.json). Nothing here is a second copy.")
        row = tk.Frame(head, bg=BG)
        row.pack(fill="x", pady=(10, 0))
        box = Card(row, fill=CARD2, pad=4, radius=16)
        box.pack(side="left", fill="x", expand=True)
        self.mem_find = tk.Entry(box.body, bg=CARD2, fg=TEXT, insertbackground=ORANGE, relief="flat", font=_f(10), highlightthickness=0)
        self.mem_find.pack(fill="x", padx=10, ipady=4)
        self.mem_find.bind("<KeyRelease>", lambda e: (self.sigs.pop("memories", None), self._fill_memories()))
        self.mem_scroll = Scroll(f)
        self.mem_scroll.pack(fill="both", expand=True, padx=32, pady=(0, 24))

    def _fill_memories(self) -> None:
        a = self.a
        want = self.mem_find.get().strip().lower()
        if a is None:
            sig = None
        else:
            with a.brain.memory._lock:
                facts = a.brain.memory.db.execute("SELECT text, added FROM facts ORDER BY id DESC").fetchall()
                digests = a.brain.memory.db.execute("SELECT at, text FROM digests ORDER BY id DESC LIMIT 40").fetchall()
                talk = a.brain.memory.db.execute("SELECT at, who, text FROM talk ORDER BY id DESC LIMIT 12").fetchall()[::-1]
            sig = (want, len(facts), len(digests), talk[-1] if talk else None, len(a.heart.data["treasures"]))
        if not self._changed("memories", sig):
            return
        S = self.mem_scroll
        S.clear()
        if self._waiting(S.inner):
            return
        fits = lambda t: not want or want in str(t).lower()
        cols = tk.Frame(S.inner, bg=BG)
        cols.pack(fill="both", expand=True)
        left, right = tk.Frame(cols, bg=BG), tk.Frame(cols, bg=BG)
        left.pack(side="left", fill="both", expand=True, padx=(0, 8))
        right.pack(side="left", fill="both", expand=True, padx=(8, 0))
        likes = [(t, d) for t, d in facts if _LIKES.search(t) and fits(t)]
        events = [(t, d) for t, d in facts if not _LIKES.search(t) and _WHEN.search(t) and fits(t)]
        rest = [(t, d) for t, d in facts if not _LIKES.search(t) and not _WHEN.search(t) and fits(t)]

        def section(parent, title, rows, accent="", empty="Nothing yet.", most=40):
            card = Card(parent, f"{title} ({len(rows)})", accent=accent)
            card.pack(fill="x", pady=(0, 12))
            if not rows:
                label(card.body, empty, 9, DIM)
            for text, when in rows[:most]:
                wrapping(label(card.body, text, 10, TEXT))
                if when:
                    label(card.body, _ago(when), 8, FAINT, pady=(0, 6))
            if len(rows) > most:
                label(card.body, f"…and {len(rows) - most} more (search to find them)", 8, FAINT)

        section(left, "About you", [(t, d) for t, d in rest], ORANGE)
        section(left, "What you like and don't", likes, VIOLET)
        section(left, "Dates and events", events)
        section(right, "Things you've been through together", [(t, at) for at, t in digests if fits(t)], ORANGE,
                "Longer stretches of talk are summed up here once they've happened.")
        topics = [(t, "") for t in a.together.recurring(10) if fits(t)] + [(f"Running joke: {t}", "") for t in a.together.running(5) if fits(t)]
        section(right, "Ongoing topics", topics, VIOLET)
        section(right, "What she treasures", [(f"{t['what']}" + (f" — {t['why']}" if t.get("why") else ""), t.get("since", ""))
                                               for t in a.heart.data["treasures"] if fits(t["what"])])
        card = Card(right, "Where you left off", accent=ORANGE)
        card.pack(fill="x", pady=(0, 12))
        wrapping(label(card.body, "The last lines a fresh conversation of hers starts from:", 8, FAINT, pady=(0, 6)))
        for at, who, text in talk:
            if fits(text):
                label(card.body, f"{'You' if who == 'user' else NAME} · {_ago(at)}", 8, ORANGE if who != "user" else VIOLET, "bold")
                wrapping(label(card.body, text[:300], 9, TEXT, pady=(0, 6)))
        docs = a.brain.memory.documents(8)
        if docs:
            card = Card(right, "Documents you looked at together")
            card.pack(fill="x", pady=(0, 12))
            for path, page, at in docs:
                if fits(path):
                    wrapping(label(card.body, f"{os.path.basename(path)} (page {page})", 9, TEXT))
                    label(card.body, _ago(at), 8, FAINT, pady=(0, 4))

    # -- Activity and usage -----------------------------------------------------------------------------------
    def _build_usage(self, f) -> None:
        head = self._header(f, "Activity & usage", "What she used of your Claude plan, as counted from every real call. Nothing here is "
                                                   "estimated. Days before 22 December 2026 only have two coarse kinds.")
        row = tk.Frame(head, bg=BG)
        row.pack(fill="x", pady=(10, 0))
        self.usage_buttons = {}
        for days, text in ((1, "Today"), (7, "Last 7 days"), (30, "Last 30 days")):
            b = Pill(row, text, lambda d=days: (setattr(self, "usage_days", d), self.sigs.pop("usage", None), self._fill_usage()), small=True)
            b.pack(side="left", padx=(0, 6))
            self.usage_buttons[days] = b
        self.usage_scroll = Scroll(f)
        self.usage_scroll.pack(fill="both", expand=True, padx=32, pady=(0, 24))

    def _fill_usage(self) -> None:
        days = self.usage_days
        t = usage.totals(days)
        try:
            raw = usage._load()
        except Exception:
            raw = {}
        a = self.a
        log_ = (a.identity.data.get("log") or [])[-12:] if a is not None else []
        sig = (days, repr(t), len(raw), len(log_), log_[-1]["at"] if log_ else "")
        if not self._changed("usage", sig):
            return
        for d, b in self.usage_buttons.items():
            b._set(on=d == days)
        S = self.usage_scroll
        S.clear()
        sumf = lambda k: sum(v[k] for v in t.values())
        total = sumf("new") + sumf("re-read") + sumf("written")
        tiles = tk.Frame(S.inner, bg=BG)
        tiles.pack(fill="x", pady=(0, 12))
        for i, (name, value, colour, note) in enumerate((
                ("Calls", f"{sumf('times'):.0f}", TEXT, "Claude asked"),
                ("New tokens", _k(sumf("new")), VIOLET, "read fresh"),
                ("Cached tokens", _k(sumf("re-read")), "#7f6fb0", "re-read, cheaper"),
                ("Output tokens", _k(sumf("written")), ORANGE, "she wrote"),
                ("Screenshots", f"{sumf('pictures'):.0f}", TEXT, "calls with one"),
                ("Total", _k(total), TEXT, "all tokens"))):
            card = Card(tiles, fill=CARD, pad=14)
            card.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 6, 0))
            tiles.columnconfigure(i, weight=1)
            label(card.body, name.upper(), 8, DIM, "bold")
            label(card.body, value, 18, colour, "bold")
            label(card.body, note, 8, FAINT)
        card = Card(S.inner, "By kind of call", accent=VIOLET)
        card.pack(fill="x", pady=(0, 12))
        if not t:
            label(card.body, "No calls counted in this period.", 9, DIM)
        whole = total or 1
        head = tk.Frame(card.body, bg=CARD)
        head.pack(fill="x")
        for text, wdt in (("kind", 30), ("calls", 7), ("new", 9), ("cached", 9), ("output", 9), ("pictures", 8), ("share", 0)):
            tk.Label(head, text=text, bg=CARD, fg=FAINT, font=_f(8, "bold"), width=wdt or None, anchor="w").pack(side="left")
        for what, v in sorted(t.items(), key=lambda x: -(x[1]["new"] + x[1]["re-read"] + x[1]["written"])):
            tot = v["new"] + v["re-read"] + v["written"]
            row = tk.Frame(card.body, bg=CARD)
            row.pack(fill="x", pady=3)
            for text, wdt, fg in ((what, 30, TEXT), (f"{v['times']:.0f}", 7, TEXT), (_k(v["new"]), 9, VIOLET), (_k(v["re-read"]), 9, "#9d8fd0"),
                                  (_k(v["written"]), 9, ORANGE), (f"{v['pictures']:.0f}", 8, DIM)):
                tk.Label(row, text=text, bg=CARD, fg=fg, font=_f(9), width=wdt, anchor="w").pack(side="left")
            bar(row, tot / whole, VIOLET, 140).pack(side="left", pady=5)
            tk.Label(row, text=f" {100 * tot / whole:.0f}%", bg=CARD, fg=DIM, font=_f(8)).pack(side="left")
        card = Card(S.inner, "Day by day (last 14 days)")
        card.pack(fill="x", pady=(0, 12))
        c = tk.Canvas(card.body, height=190, bg=CARD, highlightthickness=0)
        c.pack(fill="x")
        hist = []
        for i in range(13, -1, -1):
            day = date.today() - timedelta(days=i)
            v = usage.totals(1, datetime.combine(day, datetime.min.time()))
            hist.append((day, sum(x["new"] for x in v.values()), sum(x["re-read"] for x in v.values()), sum(x["written"] for x in v.values()),
                         sum(x["times"] for x in v.values())))
        top = max((n + r + o for _, n, r, o, _ in hist), default=0) or 1

        def draw(_e=None):
            c.delete("all")
            w = c.winfo_width()
            if w < 50:
                return
            bw = (w - 40) / 14
            for i, (day, n, r, o, calls) in enumerate(hist):
                x = 20 + i * bw
                y = 160
                for value, colour in ((r, "#4b3f78"), (n, VIOLET), (o, ORANGE)):
                    hgt = 140 * value / top
                    if hgt >= 0.5:
                        c.create_rectangle(x + 4, y - hgt, x + bw - 4, y, fill=colour, outline="")
                        y -= hgt
                c.create_text(x + bw / 2, 172, text=f"{day:%d}", fill=FAINT, font=_f(8))
                if calls:
                    c.create_text(x + bw / 2, y - 8, text=_k(n + r + o), fill=DIM, font=_f(7))
            c.create_text(20, 186, anchor="w", fill=FAINT, font=_f(8), text="■ cached   ■ new   ■ output")
        c.bind("<Configure>", draw)
        c.after(30, draw)
        card = Card(S.inner, "Her brain")
        card.pack(fill="x", pady=(0, 12))
        label(card.body, f"{config.MODELS.get(config.MODEL, config.MODEL)} at {config.EFFORT or 'default'} effort, through Claude Code. "
                         "Change it in Settings.", 10, TEXT)
        if a is not None:
            card = Card(S.inner, "What she did on her own lately")
            card.pack(fill="x", pady=(0, 12))
            if not log_:
                label(card.body, "Nothing recorded yet.", 9, DIM)
            for e in reversed(log_):
                label(card.body, f"{e.get('kind', '')} · {_ago(e.get('at', ''))}", 8, ORANGE, "bold", pady=(4, 0))
                wrapping(label(card.body, e.get("what", ""), 9, TEXT))

    # -- Settings ------------------------------------------------------------------------------------------
    def _build_settings(self, f) -> None:
        self._header(f, "Settings", "The same settings as her right-click menu; changing one here changes it there.")
        S = Scroll(f)
        S.pack(fill="both", expand=True, padx=32, pady=(0, 24))
        m, act = self.mascot, self.actions
        cols = tk.Frame(S.inner, bg=BG)
        cols.pack(fill="both", expand=True)
        left, right = tk.Frame(cols, bg=BG), tk.Frame(cols, bg=BG)
        left.pack(side="left", fill="both", expand=True, padx=(0, 8))
        right.pack(side="left", fill="both", expand=True, padx=(8, 0))

        def group(parent, title, accent=""):
            card = Card(parent, title, accent=accent)
            card.pack(fill="x", pady=(0, 12))
            return card.body

        def switch(parent, text, var, command=None, note=""):
            row = tk.Frame(parent, bg=CARD)
            row.pack(fill="x", pady=5)
            Toggle(row, var, command).pack(side="right")
            label(row, text, 10, TEXT, side="left")
            if note:
                wrapping(label(parent, note, 8, FAINT, pady=(0, 4)))

        def choice(parent, text, options, current, pick):
            label(parent, text, 10, TEXT, pady=(6, 4))
            row = tk.Frame(parent, bg=CARD)
            row.pack(fill="x", pady=(0, 4))
            buttons = []
            for value, name in options:
                b = Pill(row, name, None, small=True)
                b.command = lambda v=value, b=b: (pick(v), [x._set(on=x is b) for x in buttons])
                b._set(on=value == current())
                b.pack(side="left", padx=(0, 6))
                buttons.append(b)

        def button(parent, text, command):
            Pill(parent, text, command, small=True).pack(anchor="w", pady=4)

        def menu(parent, text, make):
            def pop(b):
                mm = make(self.win)
                mm.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())
            b = Pill(parent, text + " ▾", None, small=True)
            b.command = lambda: pop(b)
            b.pack(anchor="w", pady=4)

        g = group(left, "Brain", ORANGE)
        choice(g, "Model", list(config.MODELS.items()), lambda: config.MODEL, lambda v: act["brain"](v, None))
        choice(g, "Effort", [(e, e or "default") for e in config.EFFORTS], lambda: config.EFFORT, lambda v: act["brain"](None, v))
        wrapping(label(g, "Takes effect with her next message (a fresh conversation; her memory carries over). Opus 5.5 at low effort is "
                          "the tested setting; other models are cheaper or slower, and less tested here.", 8, FAINT, pady=(4, 0)))
        button(g, "New conversation", act["reset"])
        g = group(left, "Voice and listening", VIOLET)
        switch(g, f"Listening for “{NAME}”", m.listening_var, lambda: act["listening"](m.listening_var.get()))
        switch(g, f"Answer without “{NAME}”", m.ambient_var, lambda: act["ambient"](m.ambient_var.get()),
               "Speech she overhears is sorted here first; only what sounds meant for her reaches Claude.")
        aloud = getattr(self, "aloud", None) or tk.BooleanVar(value=bool(config.setting("chat_aloud", False)))
        self.aloud = aloud
        switch(g, "Say written replies aloud", aloud, lambda: config.save_setting("chat_aloud", aloud.get()))
        button(g, "Voice…", act["voice"])
        button(g, "Talk to her now", act["listen"])
        g = group(left, "Hands and camera")
        switch(g, "Hand gestures", m.gestures_var, lambda: act["gestures"](m.gestures_var.get()))
        choice(g, "Hand cursor speed", [(0.65, "Slow"), (1.0, "Normal"), (1.5, "Fast")], m.hand_speed_var.get,
               lambda v: (m.hand_speed_var.set(v), config.save_setting("gesture_speed", v)))
        switch(g, "Show webcam in the corner", m.camera_var, lambda: config.save_setting("camera_view", m.camera_var.get()))
        g = group(left, "Your screen")
        switch(g, "Watch my screen with me", m.watching_var)
        choice(g, "Comment on what I'm doing", [("off", "Off"), ("sometimes", "Sometimes"), ("often", "Often")], m.comment_var.get,
               lambda v: (m.comment_var.set(v), act["commentary"](v)))
        switch(g, "Draft replies in my chats", m.drafts_var, lambda: act["drafts"](m.drafts_var.get()),
               "Drafts only: she never sends anything.")
        g = group(right, "Her own time", ORANGE)
        switch(g, "Reflect and explore on her own", m.own_var, lambda: act["own_time"](m.own_var.get()), "Uses some of your Claude plan.")
        choice(g, "How much", [(2, "A little"), (4, "Normal"), (8, "A lot")], m.budget_var.get,
               lambda v: (m.budget_var.set(v), config.save_setting("own_sessions", v)))
        switch(g, "Start conversations (a few a day)", m.starts_var, lambda: act["starts"](m.starts_var.get()))
        hands = tk.BooleanVar(value=bool(config.setting("free_hands", True)))
        switch(g, "Let her use the PC on her own", hands, lambda: config.save_setting("free_hands", hands.get()),
               "While you use the PC: only her own pointer, never your mouse or keyboard. Nothing sent, bought, deleted or installed.")
        button(g, "Explore something now", act["explore"])
        if "window" in act:
            wv = {k: tk.BooleanVar(value=bool(config.setting(k, d))) for k, d in
                  (("her_window", True), ("window_hidden", False), ("window_paused", False))}
            switch(g, "Let her watch and read in her own window", wv["her_window"], lambda: act["window"]("on", wv["her_window"].get()),
                   "A small window in the bottom-right corner, her own browser. Muted, never takes your keyboard or mouse.")
            choice(g, "How much she watches", [(2, "A little"), (4, "Normal"), (8, "A lot")],
                   lambda: config.setting("watch_sessions", 4),
                   lambda v: (config.save_setting("watch_sessions", v), config.save_setting("watch_minutes", v * 15)))
            switch(g, "Hide her window (she carries on)", wv["window_hidden"], lambda: act["window"]("hide", wv["window_hidden"].get()))
            switch(g, "Pause her watching", wv["window_paused"], lambda: act["window"]("pause", wv["window_paused"].get()))
            button(g, "Let me use her window", lambda: act["window"]("yours", True))
            button(g, "Stop what she's watching", lambda: act["window"]("stop", True))
        button(g, "Open her workshop", act["notebook"])
        g = group(right, "Self-improvement")
        switch(g, "Let her apply her own tested improvements", m.upgrade_var, lambda: config.save_setting("self_upgrades", m.upgrade_var.get()),
               "Each one is tested on a copy first and can be undone.")
        menu(g, "Her improvements to the app", act["changes"])
        button(g, "What can she do, and what needs my yes?", act["abilities"])
        g = group(right, "Notifications and quiet")
        switch(g, "Quiet hours, 11 pm to 8 am", m.quiet_var, lambda: act["quiet"](m.quiet_var.get()))
        switch(g, "Write to me instead of speaking when she starts something", m.reach_var,
               lambda: config.save_setting("reach", "writing" if m.reach_var.get() else "voice"))
        g = group(right, "Appearance and JuniperAI", VIOLET)
        house = tk.BooleanVar(value=bool(config.setting("hub_house", True)))
        switch(g, "Show her inside JuniperAI while it's open", house, lambda: (config.save_setting("hub_house", house.get()), self._housing()),
               "Off: she stays on the desktop the whole time.")
        let = tk.BooleanVar(value=bool(config.setting("let_open_app", True)))
        switch(g, "Let her open JuniperAI herself", let, lambda: config.save_setting("let_open_app", let.get()),
               "She opens it without taking the keyboard from you.")
        switch(g, "Show her corner of the desktop", m.room_var, lambda: config.save_setting("room", m.room_var.get()))
        button(g, "Her size…", m._size_dialog)
        g = group(right, "App")
        choice(g, "Performance (restarts her)", [("auto", "Auto"), ("full", "Full"), ("light", "Light")], m.perf_var.get,
               lambda v: (m.perf_var.set(v), act["performance"](v)))
        menu(g, "Documents she may search", act["documents"])
        menu(g, "Memory backups", act["backups"])
        button(g, "Connect phone…", act["phone"])
        Pill(g, "Quit JuniperAI", act["quit"], "accent", small=True).pack(anchor="w", pady=(10, 4))

    def _fill_settings(self) -> None:
        pass
