"""Floating document panels: glassy sheets the companion summons, arranges, marks and dismisses.

Plain 2D pictures in see-through windows (layered.py); nothing is drawn unless something on a panel changes or
moves. Only the page on show is rendered, on a background thread, and closing a panel drops everything it held.

Mouse: click to focus, drag the title to move, drag the corner to resize, drag over text to select it, wheel to
scroll (at the end it turns the page), Ctrl+wheel to zoom, right-click for what to do with it.
Keys (Ctrl+Alt+D focuses the front panel): Left/Right or PageUp/PageDown turn pages, Up/Down scroll, Home/End,
+/- zoom, 0 fits the width, R rotates, I switches between dark and paper colours, F makes it large, Ctrl+A and
Ctrl+C select and copy, Ctrl+arrows move it, Tab goes to the next panel, Menu key or Shift+F10 opens the menu, Esc closes.
"""

from __future__ import annotations

import ctypes
import functools
import logging
import os
import queue
import subprocess
import threading
import time
import tkinter as tk
from dataclasses import dataclass, field

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .documents import Doc, DocError, Word, lines, match
from .layered import LayeredWindow

log = logging.getLogger(__name__)
_user = ctypes.WinDLL("user32", use_last_error=True)
_user.GetAncestor.restype, _user.GetAncestor.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_uint]
_user.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
_user.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
_user.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint]

MOST = 6  # panels at once
_AMBER, _TEAL, _INK = (95, 165, 244), (178, 190, 92), (18, 13, 11)  # BGR: its own orange, a cool edge, the glass
_BUTTONS = ("prev", "next", "out", "in", "turn", "colours", "menu")
_SIGNS = {"prev": "‹", "next": "›", "out": "−", "in": "+", "turn": "↻", "colours": "◐", "menu": "⋯", "close": "×"}


@dataclass(eq=False)
class Panel:
    id: int
    doc: Doc
    page: int = 0
    area: tuple | None = None  # only this part of the page is shown (a formula, a diagram)
    private: bool = False  # never in screenshots, and its text never reaches Claude
    marks: list = field(default_factory=list)  # (page, boxes, note)
    note: str = ""
    zoom: float = 1.0
    turn: int = 0  # quarter turns clockwise
    paper: bool | None = None  # True: original colours; None: whatever suits the page
    size: tuple[int, int] = (480, 640)
    at: tuple[float, float] = (0, 0)
    goal: tuple[float, float] = (0, 0)
    scroll: tuple[float, float] = (0.0, 0.0)
    moved: bool = False  # the user put it there: leave it alone
    words: list[Word] = field(default_factory=list)  # on the page on show
    picked: tuple[int, int] | None = None  # selected words
    closing: bool = False

    @property
    def selected(self) -> str:
        if not self.picked:
            return ""
        a, b = sorted(self.picked)
        return " ".join(w.text for w in self.words[a:b + 1])


def _turned(x: float, y: float, turn: int) -> tuple[float, float]:
    for _ in range(turn % 4):
        x, y = 1 - y, x
    return x, y


def _box(box, turn: int):
    (x0, y0), (x1, y1) = _turned(box[0], box[1], turn), _turned(box[2], box[3], turn)
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def dark(rgb: np.ndarray) -> np.ndarray:
    """A white page as light text on dark glass, colours kept (only lightness is flipped). BGR."""
    hls = cv2.cvtColor(rgb, cv2.COLOR_RGB2HLS)
    hls[..., 1] = _flip()[hls[..., 1]]
    out = cv2.cvtColor(hls, cv2.COLOR_HLS2BGR)
    return cv2.add(out, (16, 11, 9, 0))


@functools.lru_cache(1)
def _flip() -> np.ndarray:
    v = 1 - np.arange(256) / 255
    return np.round(v ** 0.8 * 232).astype(np.uint8)


@functools.lru_cache(16)
def _font(size: int, bold: bool = False, signs: bool = False):
    try:
        return ImageFont.truetype("seguisym.ttf" if signs else "seguisb.ttf" if bold else "segoeui.ttf", size)
    except OSError:
        return ImageFont.load_default(size)


def _write(img: np.ndarray, x: int, y: int, text: str, size: int, colour, bold: bool = False, most: int = 0,
           signs: bool = False) -> int:
    """Draw text on a BGRA picture (not see-through); returns its width."""
    font = _font(size, bold, signs)
    if most:
        while text and font.getlength(text) > most:
            text = text[:-2].rstrip("… ") + "…" if len(text) > 2 else ""
    if not text:
        return 0
    w, h = int(font.getlength(text)) + 3, int(size * 1.5)
    mask = Image.new("L", (w, h))
    ImageDraw.Draw(mask).text((0, 0), text, 255, font)
    y0, x0 = max(y, 0), max(x, 0)
    spot = img[y0:y + h, x0:x + w]
    m = np.asarray(mask, np.float32)[y0 - y:y0 - y + spot.shape[0], x0 - x:x0 - x + spot.shape[1], None] / 255
    if m.size:
        spot[:] = (spot * (1 - m) + np.array([*colour, 255], np.float32) * m).astype(np.uint8)
    return w


@functools.lru_cache(8)
def _glass(w: int, h: int, sf: float, front: bool) -> np.ndarray:
    """The empty sheet: dark glass, a thin lit edge, corner brackets, faint scan lines. Premultiplied BGRA."""
    img = np.zeros((h, w, 4), np.float32)
    big = Image.new("L", (w, h))
    ImageDraw.Draw(big).rounded_rectangle((6, 6, w - 7, h - 7), 10 * sf, 255)
    shape = np.asarray(big, np.float32) / 255
    halo = cv2.GaussianBlur(shape, (0, 0), 3.5) * (0.5 if front else 0.22)
    edge = np.clip(shape - cv2.erode(shape, np.ones((3, 3))), 0, 1)
    body = np.array(_INK, np.float32) * np.linspace(1.5, 0.85, h, dtype=np.float32)[:, None, None]
    body[::3] += 4
    img[..., :3] = np.array(_AMBER, np.float32) * halo[..., None] * (1 - shape[..., None]) + body * (0.86 * shape[..., None])
    img[..., 3] = 255 * (halo * (1 - shape) + 0.86 * shape)
    colour = np.array([*_AMBER, 255], np.float32) * (1.0 if front else 0.55)
    img = img * (1 - edge[..., None]) + colour * edge[..., None]
    n, t = int(22 * sf), max(2, round(2 * sf))
    for ys, xs in ((slice(3, 3 + t), slice(3, n)), (slice(3, n), slice(3, 3 + t)), (slice(h - 3 - t, h - 3), slice(w - n, w - 3)),
                   (slice(h - n, h - 3), slice(w - 3 - t, w - 3))):
        img[ys, xs] = np.array([*_TEAL, 255], np.float32)
    return img.astype(np.uint8)


class _Window:
    """One panel on the screen."""

    def __init__(self, view: "PanelView", panel: Panel) -> None:
        self.view, self.p, sf = view, panel, view.sf
        self.page: np.ndarray | None = None  # the page as BGR, at the width on show
        self.page_key = self.wanted = None
        self.plain = True  # a white page that can go dark
        self.born, self.dying = time.perf_counter(), 0.0
        self.slide: tuple | None = None  # (old body, direction, since): a page turning
        self.dirty, self.shown = True, False
        self.drag: tuple | None = None
        self.win = tk.Toplevel(view.root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.title(panel.doc.path.name)
        self.win.attributes("-topmost", True)
        self.win.update_idletasks()
        self.hwnd = _user.GetAncestor(self.win.winfo_id(), 2)
        _user.SetWindowLongW(self.hwnd, -20, _user.GetWindowLongW(self.hwnd, -20) | 0x80)  # not in Alt+Tab
        if panel.private and not _user.SetWindowDisplayAffinity(self.hwnd, 0x11):  # left out of every screenshot
            self.win.destroy()
            raise DocError("Windows can't keep that private document out of screenshots, so I won't show it")
        self.layer = LayeredWindow(self.hwnd)
        self.head, self.foot, self.pad = round(36 * sf), round(34 * sf), round(12 * sf)
        for what, do in (("<ButtonPress-1>", self._press), ("<B1-Motion>", self._drag), ("<ButtonRelease-1>", self._release),
                         ("<Button-3>", self._menu), ("<MouseWheel>", self._wheel), ("<Key>", self._key),
                         ("<FocusIn>", lambda e: view.focus(self)), ("<Motion>", self._hover)):
            self.win.bind(what, do)

    # -- where things are, inside the window
    @property
    def body(self) -> tuple[int, int, int, int]:
        w, h = self.p.size
        return self.pad, self.head, w - self.pad, h - self.foot

    def buttons(self) -> dict[str, tuple[int, int, int, int]]:
        w, h = self.p.size
        s, y = self.foot - 8, h - self.foot + 1
        out = {"close": (w - self.pad - s, 8, w - self.pad, 8 + s)}
        for i, name in enumerate(_BUTTONS):
            x = w - self.pad - round(14 * self.view.sf) - (len(_BUTTONS) - i) * (s + 2)
            out[name] = (x, y, x + s, y + s)
        return out

    def _on_button(self, x: int, y: int) -> str:
        return next((n for n, (a, b, c, d) in self.buttons().items() if a <= x < c and b <= y < d), "")

    # -- drawing
    def key(self) -> tuple:
        x0, _, x1, _ = self.body
        return self.p.page, self.p.area, self.p.turn, round((x1 - x0) * self.p.zoom), self.p.paper

    def paper(self) -> bool:
        return not self.plain if self.p.paper is None else self.p.paper

    def picture(self) -> np.ndarray:
        """The part of the page on show, as big as the body (BGR)."""
        x0, y0, x1, y1 = self.body
        w, h = x1 - x0, y1 - y0
        out = np.full((h, w, 3), _INK, np.uint8)
        if self.page is None:
            return out
        ph, pw = self.page.shape[:2]
        sx = round(max(0.0, min(self.p.scroll[0], pw - w)))
        sy = round(max(0.0, min(self.p.scroll[1], ph - h)))
        self.p.scroll = (sx, sy)
        part = self.page[sy:sy + h, sx:sx + w]
        ox, oy = (w - part.shape[1]) // 2, max(0, (h - part.shape[0]) // 2)
        spot = out[oy:oy + part.shape[0], ox:ox + part.shape[1]]
        spot[:] = part
        self.offset = (ox - sx, oy - sy)
        if self.page_key[0] != self.p.page:  # the next page is still being drawn
            return out
        paper = self.paper()

        def tint(box, colour, strength: float, line: bool = False) -> None:
            a, b, c, d = _box(box, self.p.turn)
            l, t = round(a * pw) + self.offset[0] - 2, round(b * ph) + self.offset[1] - 1
            r, u = round(c * pw) + self.offset[0] + 2, round(d * ph) + self.offset[1] + 1
            l, t, r, u = max(l, 0), max(t, 0), min(r, w), min(u, h)
            if r <= l or u <= t:
                return
            s = out[t:u, l:r]
            col = np.array(colour, np.float32)
            s[:] = (s * (1 - strength) + (s * (col / 255) if paper else np.maximum(s, col * 0.9)) * strength).astype(np.uint8)
            if line:
                out[max(u - 2, 0):u, l:r] = colour

        notes = []
        for page, boxes, note in self.p.marks:
            if page == self.p.page:
                for b in boxes:
                    tint(b, _AMBER, 0.5 if paper else 0.38, True)
                if note and boxes:
                    notes.append((boxes[-1], note))
        if self.p.picked:
            a, b = sorted(self.p.picked)
            for box in lines(self.p.words, a, b):
                tint(box, (235, 175, 90), 0.5)
        for box, note in notes:
            self._callout(out, box, note, pw, ph)
        return out

    def _callout(self, out: np.ndarray, box, note: str, pw: int, ph: int) -> None:
        """A small label by a highlight."""
        sf, (h, w) = self.view.sf, out.shape[:2]
        size, font = round(13 * sf), _font(round(13 * sf))
        rows, row = [], ""
        for word in note[:160].split():
            if font.getlength(f"{row} {word}") > min(w - 24, 270 * sf) and row:
                rows.append(row)
                row = word
            else:
                row = f"{row} {word}".strip()
        rows = [*rows, row][:4]
        bw, bh = round(max(font.getlength(r) for r in rows)) + 18, round(len(rows) * size * 1.4) + 10
        a, t, c, d = _box(box, self.p.turn)
        (ox, oy), taken = self.offset, [_box(x.box, self.p.turn) for x in self.p.words]
        left, right, up, down = a * pw + ox, c * pw + ox, t * ph + oy, d * ph + oy
        if down < 0 or up > h or bw > w:
            return

        def covers(spot) -> float:  # how much text would be hidden there
            x, y = spot
            return sum(x < r * pw + ox and x + bw > l * pw + ox and y < u * ph + oy and y + bh > v * ph + oy for l, v, r, u in taken)

        spots = [(right + 12, (up + down - bh) / 2), (left - bw - 12, (up + down - bh) / 2), (left + 12, down + 7), (left + 12, up - bh - 7),
                 (w - bw - 6, down + 7), (w - bw - 6, up - bh - 7), (w - bw - 6, (up + down - bh) / 2)]
        spots = [(x, y) for x, y in spots if 2 <= x <= w - bw - 2 and 2 <= y <= h - bh - 2]
        if not spots:
            return
        x, y = map(round, min(spots, key=covers))
        out[y:y + bh, x:x + bw] = (40, 28, 22)
        cv2.rectangle(out, (x, y), (x + bw - 1, y + bh - 1), _TEAL, 1, cv2.LINE_AA)
        label = np.dstack([out[y:y + bh, x:x + bw], np.full((bh, bw), 255, np.uint8)])
        for i, r in enumerate(rows):
            _write(label, 9, 4 + round(i * size * 1.4), r, size, (226, 236, 244))
        out[y:y + bh, x:x + bw] = label[..., :3]

    def draw(self, now: float) -> np.ndarray:
        (w, h), sf, p = self.p.size, self.view.sf, self.p
        front = self.view.front is self
        img = _glass(w, h, sf, front).copy()
        x0, y0, x1, y1 = self.body
        body = self.picture()
        if self.slide:
            old, way, since = self.slide
            k = min(1.0, (now - since) / 0.2)
            k = 1 - (1 - k) ** 3
            if k >= 1 or old.shape != body.shape:
                self.slide = None
            else:
                both = np.hstack([old, body] if way > 0 else [body, old])
                at = round((x1 - x0) * (k if way > 0 else 1 - k))
                body = both[:, at:at + x1 - x0]
        img[y0:y1, x0:x1, :3] = cv2.convertScaleAbs(body, alpha=0.95)
        img[y0:y1, x0:x1, 3] = 242
        ty = (self.head - round(20 * sf)) // 2 + 4
        n = _write(img, self.pad, ty, str(p.id), round(14 * sf), _AMBER, True) + round(8 * sf)
        name = p.note or p.doc.path.name
        _write(img, self.pad + n, ty, name, round(14 * sf), (232, 240, 246), True, most=w - 2 * self.pad - n - round(40 * sf))
        where = f"{p.page + 1} / {p.doc.pages}" + ("  private" if p.private else "") + ("  part" if p.area else "")
        buttons = self.buttons()
        _write(img, self.pad, h - self.foot + round(7 * sf), where, round(12 * sf), (190, 200, 206), most=buttons["prev"][0] - self.pad - 6)
        for name, (a, b, c, d) in buttons.items():
            off = name == "prev" and p.page == 0 or name == "next" and p.page >= p.doc.pages - 1
            if self.view.hovered == (self, name) and not off:
                img[b:d, a:c] = (62, 48, 40, 255)
            size = round(17 * sf)
            sign = _SIGNS[name]
            _write(img, round((a + c - _font(size, signs=True).getlength(sign)) / 2), round((b + d) / 2 - size * 0.78), sign,
                   size, (90, 96, 100) if off else (226, 234, 240), signs=True)
        for i in range(3):  # the corner to drag
            cv2.circle(img, (w - 12 - i * 5, h - 12), 1, (*_TEAL, 255), -1)
        return img

    def show(self, now: float) -> bool:
        """Draw if needed; True while something is still moving."""
        p, calm = self.p, self.view.calm
        grown = 1.0 if calm else min(1.0, (now - self.born) / 0.28)
        if self.dying:
            grown = 0.0 if calm else max(0.0, 1 - (now - self.dying) / 0.18)
        gx, gy = p.goal[0] - p.at[0], p.goal[1] - p.at[1]
        moving = abs(gx) + abs(gy) > 1
        if moving and not calm:
            k = min(1.0, self.view.dt * 13)
            p.at = (p.at[0] + gx * k, p.at[1] + gy * k)
        else:
            p.at = p.goal
            moving = False
        picture = None
        sliding = self.slide is not None
        if self.dirty or sliding or grown < 1 or self.layer.pixels is None or getattr(self, "partial", False):
            picture = self.draw(now)
            self.dirty = False
            self.partial = grown < 1
            if grown < 1:  # it unfolds from a bright line
                ease = 1 - (1 - grown) ** 3
                h = picture.shape[0]
                half = max(2, round(h * ease / 2))
                a, b = max(0, h // 2 - half), min(h, h // 2 + half)
                picture[:a], picture[b:] = 0, 0
                for y in (a, b - 2):
                    picture[y:y + 2, 10:-10] = (*_AMBER, 255)
        self.layer._blend.alpha = round(255 * min(1.0, grown * 1.6))
        self.layer.show(picture, round(p.at[0]), round(p.at[1]))
        if not self.shown:
            self.shown = True
            self.win.geometry(f"{p.size[0]}x{p.size[1]}+{round(p.at[0])}+{round(p.at[1])}")
            self.win.deiconify()
            self.win.attributes("-topmost", True)
        if self.dying and grown <= 0:
            self.view.drop(self)
            return False
        return moving or grown < 1 or bool(self.dying) or self.slide is not None

    # -- the mouse and the keyboard
    def _word_at(self, x: int, y: int) -> int | None:
        if self.page is None or not self.p.words or self.page_key != self.key():
            return None
        x0, y0, *_ = self.body
        ph, pw = self.page.shape[:2]
        fx, fy = (x - x0 - self.offset[0]) / pw, (y - y0 - self.offset[1]) / ph
        fx, fy = _turned(fx, fy, -self.p.turn)
        tall = ph / pw if self.p.turn % 2 == 0 else pw / ph

        def far(i: int) -> float:
            a, b, c, d = self.p.words[i].box
            return max(a - fx, fx - c, 0) + max(b - fy, fy - d, 0) * tall * 3

        return min(range(len(self.p.words)), key=far)

    def _press(self, e) -> None:
        self.win.focus_force()
        self.view.focus(self)
        w, h = self.p.size
        if name := self._on_button(e.x, e.y):
            self.drag = ("button", name)
            return
        x0, y0, x1, y1 = self.body
        if e.x > w - 26 and e.y > h - 26:
            self.drag = ("size", e.x_root - w, e.y_root - h)
        elif x0 <= e.x < x1 and y0 <= e.y < y1:
            self.p.picked = None
            self.drag = ("text", self._word_at(e.x, e.y))
            self.touch()
        else:
            self.drag = ("move", e.x_root - self.p.at[0], e.y_root - self.p.at[1])

    def _drag(self, e) -> None:
        if not self.drag:
            return
        what = self.drag[0]
        if what == "move":
            self.p.at = self.p.goal = (e.x_root - self.drag[1], e.y_root - self.drag[2])
            self.p.moved = True
            self.view.run()
        elif what == "size":
            self.resize(e.x_root - self.drag[1], e.y_root - self.drag[2], final=False)
            self.p.moved = True
        elif what == "text" and self.drag[1] is not None:
            to = self._word_at(e.x, e.y)
            if to is not None and (to != self.drag[1] or self.p.picked):
                self.p.picked = (self.drag[1], to)
                self.touch()

    def _release(self, e) -> None:
        drag, self.drag = self.drag, None
        if drag and drag[0] == "button" and self._on_button(e.x, e.y) == drag[1]:
            self.press_button(drag[1])
        elif drag and drag[0] == "size":
            self.fetch()

    def press_button(self, name: str) -> None:
        p = self.p
        if name in ("prev", "next"):
            self.go(p.page + (1 if name == "next" else -1))
        elif name in ("in", "out"):
            self.zoom(p.zoom * (1.25 if name == "in" else 0.8))
        elif name == "turn":
            p.turn, p.scroll = (p.turn + 1) % 4, (0, 0)
            self.fetch()
        elif name == "colours":
            p.paper = not self.paper()
            self.fetch()
        elif name == "menu":
            a, b, *_ = self.buttons()["menu"]
            self.view.menu(self, round(p.at[0]) + a, round(p.at[1]) + b)
        elif name == "close":
            self.view.close(p)

    def _hover(self, e) -> None:
        now = (self, self._on_button(e.x, e.y))
        if now != self.view.hovered:
            self.view.hovered = now
            self.touch()

    def _wheel(self, e) -> None:
        if e.state & 4:
            self.zoom(self.p.zoom * (1.15 if e.delta > 0 else 1 / 1.15))
        elif e.state & 1:
            self.p.scroll = (self.p.scroll[0] - e.delta * 0.7, self.p.scroll[1])
            self.touch()
        else:
            self.scroll(-e.delta * 0.7 * self.view.sf, turn=True)

    def scroll(self, dy: float, turn: bool = False) -> None:
        x0, y0, x1, y1 = self.body
        most = max(0, (self.page.shape[0] if self.page is not None else 0) - (y1 - y0))
        at = self.p.scroll[1]
        if turn and not self.slide and self.page_key == self.key():
            if dy > 0 and at >= most - 1 and self.p.page < self.p.doc.pages - 1:
                return self.go(self.p.page + 1)
            if dy < 0 and at <= 0 and self.p.page > 0:
                return self.go(self.p.page - 1, bottom=True)
        self.p.scroll = (self.p.scroll[0], max(0.0, min(at + dy, most)))
        self.touch()

    def _menu(self, e) -> None:
        self.win.focus_force()
        self.view.focus(self)
        self.view.menu(self, e.x_root, e.y_root)

    def _key(self, e) -> str | None:
        k, ctrl, p = e.keysym, bool(e.state & 4), self.p
        if ctrl and k in ("Left", "Right", "Up", "Down"):
            step = 60 * self.view.sf
            p.goal = (p.goal[0] + {"Left": -step, "Right": step}.get(k, 0), p.goal[1] + {"Up": -step, "Down": step}.get(k, 0))
            p.moved = True
            self.view.run()
        elif ctrl and k.lower() == "c":
            self.view.copy(p.selected)
        elif ctrl and k.lower() == "a":
            p.picked = (0, len(p.words) - 1) if p.words else None
            self.touch()
        elif k in ("Right", "Next"):
            self.go(p.page + 1)
        elif k in ("Left", "Prior"):
            self.go(p.page - 1)
        elif k in ("Home", "End"):
            self.go(0 if k == "Home" else p.doc.pages - 1)
        elif k in ("Up", "Down"):
            self.scroll((70 if k == "Down" else -70) * self.view.sf)
        elif k in ("plus", "equal", "KP_Add"):
            self.zoom(p.zoom * 1.25)
        elif k in ("minus", "KP_Subtract"):
            self.zoom(p.zoom * 0.8)
        elif k == "0":
            self.zoom(1.0)
        elif k.lower() == "r":
            self.press_button("turn")
        elif k.lower() == "i":
            self.press_button("colours")
        elif k.lower() == "f":
            self.view.large(p)
        elif k == "Tab":
            self.view.next_panel(self)
        elif k in ("App", "Menu") or k == "F10" and e.state & 1:
            self.press_button("menu")
        elif k == "Escape":
            self.view.close(p)
        else:
            return None
        return "break"

    # -- changes
    def touch(self) -> None:
        self.dirty = True
        self.view.run()

    def go(self, page: int, bottom: bool = False) -> None:
        p = self.p
        page = max(0, min(page, p.doc.pages - 1))
        if page == p.page and not p.area:
            return
        if self.page is not None and not self.view.calm:
            self.slide = (self.picture(), 1 if page >= p.page else -1, 0.0)  # starts when the new page is ready
        p.page, p.area, p.picked, p.words = page, None, None, []
        p.scroll = (0, 1e9 if bottom else 0)
        self.fetch()

    def zoom(self, to: float) -> None:
        p = self.p
        to = max(0.5, min(to, 4.0))
        k = to / p.zoom
        w, h = self.body[2] - self.body[0], self.body[3] - self.body[1]
        p.scroll = ((p.scroll[0] + w / 2) * k - w / 2, (p.scroll[1] + h / 2) * k - h / 2)
        p.zoom = to
        self.fetch()

    def resize(self, w: float, h: float, final: bool = True) -> None:
        _l, t, _r, b = self.view.area()
        self.p.size = (round(max(330 * self.view.sf, min(w, 1600 * self.view.sf))), round(max(220 * self.view.sf, min(h, b - t))))
        self.touch()
        if final:
            self.fetch()

    def fetch(self) -> None:
        """Have the page drawn at the size it's needed, if it isn't already."""
        self.touch()
        self.wanted = self.key()
        if self.page_key != self.wanted:
            self.view.jobs.put(self)

    def got(self, key: tuple, page: np.ndarray, plain: bool, words: list[Word]) -> None:
        if key != self.key() or self.dying:
            return
        self.page, self.plain, self.page_key, self.p.words = page, plain, key, words
        if self.slide:
            self.slide = (*self.slide[:2], time.perf_counter())
        if self.reveal_next:
            self.reveal()
        self.touch()

    reveal_next = False

    def reveal(self) -> None:
        """Scroll to the newest highlight on this page."""
        self.reveal_next = False
        boxes = [b for pg, bs, _ in self.p.marks if pg == self.p.page for b in bs[:1]][-1:]
        if boxes and self.page is not None:
            a, t, c, _d = _box(boxes[0], self.p.turn)
            ph, pw = self.page.shape[:2]
            w, h = self.body[2] - self.body[0], self.body[3] - self.body[1]
            self.p.scroll = ((a + c) / 2 * pw - w / 2, t * ph - h / 3)

    def centre(self) -> tuple[int, int]:
        """What the mascot should look at: the newest highlight in view, or the middle of the page."""
        x0, y0, x1, y1 = self.body
        if self.page is not None and hasattr(self, "offset"):
            for pg, boxes, _ in reversed(self.p.marks):
                if pg == self.p.page and boxes:
                    a, t, c, d = _box(boxes[0], self.p.turn)
                    ph, pw = self.page.shape[:2]
                    y = (t + d) / 2 * ph + self.offset[1]
                    if 0 <= y <= y1 - y0:
                        return round(self.p.at[0] + x0 + (a + c) / 2 * pw + self.offset[0]), round(self.p.at[1] + y0 + y)
        return round(self.p.at[0] + (x0 + x1) / 2), round(self.p.at[1] + (y0 + y1) / 2)


class PanelView:
    """All panels. Everything here runs on the window thread, except post() and load()."""

    def __init__(self, root: tk.Misc, sf: float, area, ask=lambda text: None, own: set | None = None, changed=lambda: None) -> None:
        self.root, self.sf, self.area, self.ask, self.own, self.changed = root, sf, area, ask, own if own is not None else set(), changed
        self.windows: list[_Window] = []  # back to front
        self.front: _Window | None = None
        self.hovered = (None, "")
        self.inbox: queue.Queue = queue.Queue()
        self.jobs: queue.Queue = queue.Queue()
        self.done: queue.Queue = queue.Queue()
        self.thread: threading.Thread | None = None
        self.running, self.last, self.dt = False, 0.0, 1 / 60
        self.noticed = -1e9  # when something last changed: the mascot looks
        on = ctypes.c_int(1)
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)  # "animation effects" in Windows
        self.calm = not on.value

    # -- from other threads
    def post(self, do, *args) -> None:
        self.inbox.put((do, args))

    def pump(self) -> None:
        """Do what other threads asked for (called from the app's regular check)."""
        while True:
            try:
                do, args = self.inbox.get_nowait()
            except queue.Empty:
                break
            try:
                do(*args)
            except Exception:
                log.exception("Panel change failed")
        if not self.done.empty():
            self.run()

    def _load(self) -> None:
        """The thread that draws pages; it ends when there is nothing left to draw."""
        while True:
            try:
                win = self.jobs.get(timeout=3)
            except queue.Empty:
                return
            key, p = win.key(), win.p
            if win.dying or win.page_key == key or win.wanted != key:
                continue
            try:
                page, area, turn, width, paper = key
                shape = p.doc.shape(page) * ((area[3] - area[1]) / (area[2] - area[0]) if area else 1)
                straight = width if turn % 2 == 0 else round(width * shape)
                full = min(3600, round(straight / (area[2] - area[0]))) if area else straight
                rgb, plain = p.doc.render(page, max(full, 40))
                words = p.doc.words(page)
                if area:
                    h, w = rgb.shape[:2]
                    rgb = rgb[round(area[1] * h):max(round(area[3] * h), round(area[1] * h) + 8),
                              round(area[0] * w):max(round(area[2] * w), round(area[0] * w) + 8)]
                    sx, sy = area[2] - area[0], area[3] - area[1]
                    words = [Word(x.text, ((x.box[0] - area[0]) / sx, (x.box[1] - area[1]) / sy, (x.box[2] - area[0]) / sx,
                                           (x.box[3] - area[1]) / sy)) for x in words
                             if area[0] <= (x.box[0] + x.box[2]) / 2 <= area[2] and area[1] <= (x.box[1] + x.box[3]) / 2 <= area[3]]
                paper = not plain if paper is None else paper
                bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR) if paper else dark(np.ascontiguousarray(rgb))
                self.done.put((win, key, np.rot90(bgr, -turn).copy() if turn else bgr, plain, words))
            except Exception as exc:
                if not isinstance(exc, DocError):
                    log.exception("Page %d of %s could not be drawn", p.page + 1, p.doc.path.name)
                self.done.put((win, key, None, str(exc), []))

    # -- the animation: runs only while something moves or a page is on its way
    def run(self) -> None:
        if not self.running:
            self.running, self.last = True, time.perf_counter()
            self.root.after(1, self._tick)

    def _tick(self) -> None:
        now = time.perf_counter()
        self.dt, self.last = min(now - self.last, 0.05), now
        while not self.done.empty():
            win, key, page, plain, words = self.done.get()
            if page is None:
                win.slide = None
                win.p.note = f"{win.p.doc.path.name}: can't show this page"
                win.page_key = key
                win.touch()
            else:
                win.got(key, page, plain, words)
        busy = False
        for win in list(self.windows):
            try:
                busy |= win.show(now)
            except Exception:
                log.exception("A panel could not be drawn")
                self.drop(win)
        if not self.jobs.empty() and (self.thread is None or not self.thread.is_alive()):
            self.thread = threading.Thread(target=self._load, name="pages", daemon=True)
            self.thread.start()
        waiting = any(w.page_key != w.wanted and not w.dying for w in self.windows)
        self.running = busy or waiting or any(w.dirty for w in self.windows)
        if self.running:
            spent = time.perf_counter() - now
            self.root.after(max(1, round((1 / 60 if busy else 1 / 30) * 1000 - spent * 1000)), self._tick)

    # -- what can be done with panels
    def open(self, p: Panel) -> None:
        self.noticed = time.monotonic()
        l, t, r, b = self.area()
        try:
            win = _Window(self, p)
        except DocError as exc:
            log.warning("%s", exc)
            p.closing = True
            self.changed()
            return
        self.windows.append(win)
        self.own.add(win.hwnd)
        self.front = win
        win.reveal_next = bool(p.marks)
        self.arrange("side by side", only_new=True)
        p.at = (p.goal[0], p.goal[1] + 18 * self.sf)
        win.fetch()

    def _window(self, p: Panel) -> _Window | None:
        return next((w for w in self.windows if w.p is p and not w.dying), None)

    def live(self) -> list[_Window]:
        return sorted((w for w in self.windows if not w.dying), key=lambda w: w.p.id)

    def arrange(self, how: str, only_new: bool = False) -> None:
        """Side by side, a stack, or a grid. only_new: leave panels the user has placed where they are."""
        l, t, r, b = self.area()
        wins = [w for w in self.live() if not (only_new and w.p.moved)]
        if not wins:
            return
        gap, room_w, room_h = 12 * self.sf, r - l, b - t
        top_h = room_h * 0.84
        if not only_new:
            for w in wins:
                w.p.moved = False
        if how == "stack":
            h = room_h * 0.76
            for i, w in enumerate(wins):
                w.resize(min(h * 0.8, room_w * 0.5), h)
                w.p.goal = (l + room_w * 0.24 + i * 44 * self.sf, t + 14 + i * 34 * self.sf)
        else:
            rows = 2 if how == "grid" and len(wins) > 2 or len(wins) > 3 else 1
            cols = -(-len(wins) // rows)
            h = top_h if rows == 1 else (room_h - 3 * gap) / 2
            each = []
            for w in wins:
                shape = getattr(w.p, "shape", 1.35)
                each.append(min((h - w.head - w.foot) / max(shape, 0.3) + 2 * w.pad, (room_w - gap * (cols + 1)) / cols, 1000 * self.sf))
            for row in range(rows):
                part = list(zip(wins, each))[row * cols:(row + 1) * cols]
                x = l + (room_w - sum(e for _, e in part) - gap * (len(part) - 1)) / 2
                for w, e in part:
                    e = max(e, 330 * self.sf)
                    tall = min(h, (e - 2 * w.pad) * getattr(w.p, "shape", 1.35) + w.head + w.foot)
                    w.resize(e, tall)
                    w.p.goal = (x, t + gap + row * (h + gap) + (h - w.p.size[1]) / (2 if rows == 1 else 8))
                    x += e + gap
        self.noticed = time.monotonic()
        self.run()

    def large(self, p: Panel) -> None:
        """Bring it close: as tall as the screen, in the middle, in front."""
        if win := self._window(p):
            l, t, r, b = self.area()
            h = (b - t) * 0.96
            win.resize(min((h - win.head - win.foot) / max(getattr(p, "shape", 1.35), 0.3) + 2 * win.pad, (r - l) * 0.8), h)
            p.goal, p.moved = (l + (r - l - p.size[0]) / 2, t + (b - t - p.size[1]) / 2), True
            self.focus(win)
            self.noticed = time.monotonic()

    def place(self, p: Panel, where: str) -> None:
        if win := self._window(p):
            l, t, r, b = self.area()
            w, h = p.size
            x = {"left": l + 10, "right": r - w - 10}.get(where, l + (r - l - w) / 2)
            p.goal, p.moved = (x, t + (b - t - h) / 2), True
            self.focus(win)

    def scale(self, p: Panel, k: float) -> None:
        if win := self._window(p):
            w, h = p.size
            win.resize(w * k, h * k)
            p.goal, p.moved = (p.goal[0] - (p.size[0] - w) / 2, max(self.area()[1], p.goal[1] - (p.size[1] - h) / 2)), True
            self.run()

    def turn_to(self, p: Panel, page: int) -> None:
        if win := self._window(p):
            win.go(page)
            self.focus(win)

    def rotate(self, p: Panel) -> None:
        if win := self._window(p):
            win.press_button("turn")

    def mark(self, p: Panel, page: int, boxes: list, note: str) -> None:
        if win := self._window(p):
            p.marks = [m for m in p.marks if m[0] != page][-8:] + [(page, boxes, note)]
            win.reveal_next = True
            if page != p.page:
                win.go(page)
            elif win.page_key == win.key():
                win.reveal()
            self.focus(win)
            win.touch()

    def focus(self, win: _Window) -> None:
        self.noticed = time.monotonic()
        if self.front is not win and win in self.windows:
            old, self.front = self.front, win
            self.windows.remove(win)
            self.windows.append(win)
            win.win.lift()
            for w in (old, win):
                if w in self.windows:
                    w.touch()

    def take_keys(self) -> bool:
        """Give the keyboard to the front panel (Ctrl+Alt+D)."""
        wins = self.live()
        if not wins:
            return False
        win = self.front if self.front in wins else wins[-1]
        win.win.focus_force()
        self.focus(win)
        return True

    def next_panel(self, win: _Window) -> None:
        wins = self.live()
        if len(wins) > 1:
            after = wins[(wins.index(win) + 1) % len(wins)]
            after.win.focus_force()
            self.focus(after)

    def close(self, p: Panel | None) -> None:
        """None = all of them."""
        for w in self.windows:
            if (p is None or w.p is p) and not w.dying:
                w.dying, w.p.closing = time.perf_counter(), True
        self.changed()
        self.run()

    def drop(self, win: _Window) -> None:
        if win in self.windows:
            self.windows.remove(win)
        win.p.closing = True
        self.own.discard(win.hwnd)
        win.layer.release()
        win.page, win.p.words, win.p.marks, win.slide = None, [], [], None
        win.win.destroy()
        if self.front is win:
            self.front = (self.live() or [None])[-1]
            if self.front:
                self.front.touch()
        if not self.windows:
            _glass.cache_clear()
            self.hovered = (None, "")
        self.changed()

    def attention(self) -> tuple[int, int] | None:
        """Where the mascot looks while a panel is in play."""
        if self.front is None or self.front.dying or time.monotonic() - self.noticed > 8:
            return None
        return self.front.centre()

    def rects(self) -> list[tuple[int, int, int, int]]:
        return [(round(w.p.at[0]), round(w.p.at[1]), round(w.p.at[0] + w.p.size[0]), round(w.p.at[1] + w.p.size[1])) for w in self.windows]

    def copy(self, text: str) -> None:
        if text:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)

    def menu(self, win: _Window, x: int, y: int) -> None:
        p, m = win.p, tk.Menu(self.root, tearoff=0)
        if not p.private:
            this = "the selected part" if p.picked else "this page"
            m.add_command(label=f"Explain {this}", command=lambda: self.ask(f"Explain {this} of document panel {p.id}."))
            m.add_command(label="Summarise the document", command=lambda: self.ask(f"Summarise the document in panel {p.id}."))
            m.add_command(label="Find related documents", command=lambda: self.ask(f"Find documents related to the one in panel {p.id}."))
            if others := [w.p for w in self.live() if w is not win and not w.p.private]:
                m.add_command(label="Compare with the other panel" if len(others) == 1 else "Compare the open documents",
                              command=lambda: self.ask("Compare the documents in the open panels." if len(others) > 1 else
                                                       f"Compare document panels {others[0].id} and {p.id}."))
            m.add_separator()
        m.add_command(label="Copy the selected text", state="normal" if p.picked else "disabled", command=lambda: self.copy(p.selected))
        m.add_command(label="Remove highlights", state="normal" if p.marks else "disabled", command=lambda: (p.marks.clear(), win.touch()))
        m.add_command(label="Make it large", command=lambda: self.large(p))
        m.add_command(label="Side by side", command=lambda: self.arrange("side by side"))
        m.add_command(label="Stack", command=lambda: self.arrange("stack"))
        m.add_separator()
        m.add_command(label="Open in its own app", command=lambda: os.startfile(p.doc.path))
        m.add_command(label="Show in its folder", command=lambda: subprocess.Popen(f'explorer /select,"{p.doc.path}"'))
        m.add_separator()
        m.add_command(label="Close", command=lambda: self.close(p))
        m.add_command(label="Close all", command=lambda: self.close(None))
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()


def find(doc: Doc, phrase: str, start: int = 0) -> tuple[int, list, bool] | None:
    """(page, boxes, word for word?) for the first place the phrase is, looking from page `start` on."""
    near = None
    for i in [*range(start, doc.pages), *range(0, start)]:
        words = doc.words(i)
        if got := match(words, phrase):
            hit = i, lines(words, got[0], got[1]), got[2]
            if got[2]:
                return hit
            near = near or hit
    return near
