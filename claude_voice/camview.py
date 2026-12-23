"""The small webcam picture in the bottom-left corner while hand gestures are on.

It shows what the camera sees, the hand it found and what it thinks you're doing. Clicks pass straight
through it. Windows leaves it out of every screenshot, recording and screen share, so your face never ends
up in what Claude sees; if Windows can't promise that, the picture isn't shown at all.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import functools
import logging
import tkinter as tk

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .layered import LayeredWindow

log = logging.getLogger(__name__)
_user = ctypes.WinDLL("user32", use_last_error=True)
_user.GetAncestor.argtypes, _user.GetAncestor.restype = [wt.HWND, ctypes.c_uint], wt.HWND
_user.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
_user.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, wt.LONG]
_user.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
_HIDE_FROM_CAPTURE = 0x11
_VIDEO, _BAR, _MARKS = 0.40, 0.55, 0.90  # how solid the camera picture, the label strip and the hand are (1 = solid)

# what each pose is called on the picture, and its colour (BGR)
LABELS = {
    "starting": ("Starting the camera…", (170, 170, 170)), "none": ("Show me your hand", (170, 170, 170)),
    "idle": ("Resting", (200, 190, 180)), "point": ("Moving", (120, 220, 90)), "pinch": ("Click", (80, 170, 255)),
    "drag": ("Dragging", (70, 110, 250)), "rpinch": ("Right click", (240, 120, 200)), "scroll": ("Scrolling", (250, 190, 70)),
    "mclick": ("Middle click", (60, 200, 230)), "back": ("Back", (60, 200, 230)), "switch": ("Choosing a window", (90, 220, 250)),
    "yes": ("Yes", (120, 220, 90)), "no": ("No", (90, 90, 240)),
    "wave": ("Hi!", (120, 220, 90)), "shortcut": ("Shortcut", (90, 220, 250)),
}
_BONES = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10), (10, 11), (11, 12),
          (9, 13), (13, 14), (14, 15), (15, 16), (13, 17), (17, 18), (18, 19), (19, 20), (0, 17)]


@functools.lru_cache(32)
def _text(text: str, size: int) -> np.ndarray:
    """White text as a 0..1 mask."""
    try:
        font = ImageFont.truetype("seguisb.ttf", size)
    except OSError:
        font = ImageFont.load_default(size)
    x0, y0, x1, y1 = font.getbbox(text)
    img = Image.new("L", (int(x1) + 2, int(size * 1.4)))
    ImageDraw.Draw(img).text((0, 0), text, 255, font)
    return np.asarray(img, np.float32)[..., None] / 255


@functools.lru_cache(8)
def _corners(w: int, h: int) -> np.ndarray:
    """A rounded rectangle as a 0..1 mask with soft edges."""
    big = Image.new("L", (w * 4, h * 4))
    ImageDraw.Draw(big).rounded_rectangle((0, 0, w * 4 - 1, h * 4 - 1), w * 4 // 20, 255)
    return np.asarray(big.resize((w, h), Image.BOX), np.float32)[..., None] / 255


def draw(frame: np.ndarray | None, hands, pose: str, width: int, extra: str = "") -> np.ndarray:
    """The picture to show: premultiplied BGRA. hands = MediaPipe landmarks in the (mirrored) frame (a list, or one
    hand); extra = what the second hand is doing, added to the label."""
    if hands is not None and len(hands) and not isinstance(hands[0], (list, tuple)):
        hands = [hands]  # one hand: a list of points
    hands = sorted(hands or [], key=lambda h: h[9].x)  # the mouse hand (on the right) last, in its colour
    if frame is None:
        img = np.full((width * 3 // 4, width, 3), 34, np.uint8)
    else:
        img = cv2.resize(frame, (width, round(width * frame.shape[0] / frame.shape[1])), interpolation=cv2.INTER_AREA)
    h, w = img.shape[:2]
    solid = np.full((h, w), _VIDEO, np.float32)  # see-through picture, clearer hand and label
    name, colour = LABELS.get(pose, LABELS["idle"])
    if extra:
        name = f"{name} + {extra}"
    for n, hand in enumerate(hands):
        mouse = n == len(hands) - 1
        pts = [(round(p.x * w * 16), round(p.y * h * 16)) for p in hand]
        for a, b in _BONES:
            cv2.line(img, pts[a], pts[b], (40, 34, 30), max(3, w // 70), cv2.LINE_AA, 4)
            cv2.line(solid, pts[a], pts[b], _MARKS, max(3, w // 70), cv2.LINE_8, 4)
        for a, b in _BONES:
            cv2.line(img, pts[a], pts[b], (235, 235, 235), max(1, w // 160), cv2.LINE_AA, 4)
        for i in (4, 8, 12, 16, 20):
            cv2.circle(solid, pts[i], max(3, w // 70) * 16, _MARKS, -1, cv2.LINE_8, 4)
            cv2.circle(img, pts[i], max(3, w // 70) * 16, colour if mouse and i in (4, 8, 12) else (235, 235, 235), -1,
                       cv2.LINE_AA, 4)
    bar = max(20, w // 11)
    img[h - bar:] = (img[h - bar:] * 0.35).astype(np.uint8)
    solid[h - bar:] = _BAR
    cv2.circle(solid, (bar // 2 + 2, h - bar // 2), bar // 6, _MARKS, -1)
    cv2.circle(img, (bar // 2 + 2, h - bar // 2), bar // 6, colour, -1, cv2.LINE_AA)
    mask = _text(name, round(bar * .58))[:bar, :w - bar - 6]
    y, x = h - bar + (bar - mask.shape[0]) // 2, bar + 2
    y = max(y, h - bar)
    mask = mask[:h - y]
    spot = img[y:y + mask.shape[0], x:x + mask.shape[1]]
    spot[:] = (spot * (1 - mask) + 255 * mask).astype(np.uint8)
    spot = solid[y:y + mask.shape[0], x:x + mask.shape[1]]
    spot[:] = np.maximum(spot, mask[..., 0])
    shape = _corners(w, h) * solid[..., None]
    return np.dstack([img * shape, 255 * shape]).astype(np.uint8)


class CameraView:
    def __init__(self, root: tk.Misc, width: int) -> None:
        self.width = width
        self.visible = False
        self.rect: tuple[int, int, int, int] | None = None
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.update_idletasks()
        self.hwnd = _user.GetAncestor(self.win.winfo_id(), 2)
        # no focus, not in Alt+Tab, clicks go to whatever is behind
        _user.SetWindowLongW(self.hwnd, -20, _user.GetWindowLongW(self.hwnd, -20) | 0x08000000 | 0x00000080 | 0x00000020)
        self.layer = LayeredWindow(self.hwnd)
        self.safe = bool(_user.SetWindowDisplayAffinity(self.hwnd, _HIDE_FROM_CAPTURE))
        if not self.safe:
            log.warning("Windows can't keep the webcam picture out of screenshots, so it won't be shown")

    def show(self, picture: np.ndarray | None, left: int, bottom: int) -> None:
        """Put the picture's bottom-left corner at (left, bottom). None = same picture as before."""
        if not self.safe or (picture is None and self.layer.pixels is None):
            return
        h, w = picture.shape[:2] if picture is not None else self.layer.size[::-1]
        if self.layer.show(picture, left, bottom - h):
            self.rect = (left, bottom - h, left + w, bottom)
            if not self.visible:
                self.visible = True
                self.win.geometry(f"{w}x{h}+{left}+{bottom - h}")
                self.win.deiconify()
                self.win.attributes("-topmost", True)

    def hide(self) -> None:
        if self.visible:
            self.visible, self.rect = False, None
            self.win.withdraw()
            if self.layer.pixels is not None:
                self.layer.pixels[:] = 0  # don't flash an old picture next time
