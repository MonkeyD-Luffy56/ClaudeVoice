"""The companion's corner of the desktop: a few pieces of pixel furniture on the taskbar it can use.

Clicks pass straight through, it fades when your cursor comes near, and it only exists on screen while the mascot
is using it: when it wanders off, the furniture fades out and its picture is dropped from memory.
What's in it is kept in room.json, and some of it is real: the shelf holds one book per notebook entry,
the screen is lit only while it's actually working, and the window shows the time of day.
"""

from __future__ import annotations

import ctypes
import json
import logging
import re
import tkinter as tk
from datetime import datetime
from pathlib import Path

import numpy as np

from .layered import LayeredWindow
from .rig import Rig

log = logging.getLogger(__name__)
USES = ("inspect", "gaze", "read", "rest", "water")
_user = ctypes.WinDLL("user32", use_last_error=True)
_user.GetAncestor.restype = ctypes.c_void_p
_user.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
_user.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, *[ctypes.c_int] * 4, ctypes.c_uint]

_PAL = {"O": "#C8622F", "o": "#A84E24", "T": "#1F6F73", "t": "#17565A", "N": "#8B5A2B", "n": "#6E4520", "W": "#F3E9DA",
        "K": "#1E1B18", "G": "#4C9A57", "g": "#2E7D42", "Y": "#F2C84B", "S": "#7A818C", "L": "#C9CED6", "B": "#4A90E2",
        "C": "#8FD3F4", "R": "#C94B50", "M": "#8A6BC4", "D": "#22304F", "P": "#E7B7A0"}
# name: (picture, where it stands from the piece's left edge, how high it sits, which way it faces, what it does there)
PIECES: dict[str, tuple[list[str], float, float, int, str]] = {
    "chair": (["..........OO", "..........OO", "..........Oo", "..........Oo", "..........Oo", ".OOOOOOOOOOo",
               ".OOOOOOOOOOo", ".oooooooooo.", "..n......n..", "..n......n.."], 5.2, 4, -1, "rest"),
    "desk": (["........LLLLLLL", "........LsssssL", "........LsssssL", "........LsssssL", "........LLLLLLL",
              "...........S...", ".....NNNNNNNNNN", ".....nnnnnnnnnn", "......n......n.", "......n......n.",
              "......n......n.", "......n......n."], -5, 0, 1, "desk"),
    "shelf": (["NNNNNNNNN", "N.......N", "N.......N", "N.......N", "NNNNNNNNN", "N.......N", "N.......N", "N.......N",
               "NNNNNNNNN", "N.......N", "N.......N", "N.......N", "NNNNNNNNN"], 13.5, 0, -1, "read"),
    "plant": (["..G..g.", ".GGgGG.", "gGGGGg.", ".gGgGGg", "...g...", "..OOO..", "..OoO..", "..ooo.."], 11.5, 0, -1, "water"),
    "lamp": ([".YYYY.", "YYYYYY", "YYYYYY", "..SS..", "..SS..", "..SS..", "..SS..", "..SS..", "..SS..", "..SS..",
              ".SSSS."], 10, 0, -1, "idle"),
    "window": (["TTTTTTTTT", "TvvvTvvvT", "TvvvTvvvT", "TTTTTTTTT", "TvvvTvvvT", "TvvvTvvvT", "TTTTTTTTT"], 4.5, 0, 1, "gaze"),
    "globe": (["..CCC..", ".CGGCC.", ".GGCCG.", ".CGCCG.", "..CCC..", "...n...", "..nnn.."], 11, 0, -1, "inspect"),
    "telescope": ([".....SS", "...SSSS", ".SSSS..", "SSS....", "..nn...", "..nn...", ".n..n..", "n....n."], -6, 0, 1, "gaze"),
}
_WALL = {"window": 7}  # hangs this many cells above the floor
_START = ["shelf", "plant", "chair", "desk"]
_BOOKS = "RBTMYGOC"


class Room:
    """What's in the corner, and in which order (left to right)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.pieces, self.side = list(_START), "right"
        self.made: dict[str, dict] = {}  # its own designs: name -> {"pixels", "use"}
        self.version = 0  # changes with every design, so the picture is drawn again
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for name, d in (data.get("made") or {}).items():
                if isinstance(d, dict) and (good := self._design({"name": name, **d})):
                    self.made[good[0]] = good[1]
            self.pieces = [p for p in data.get("pieces", []) if p in PIECES or p in self.made][:6] or list(_START)
            self.side = "left" if data.get("side") == "left" else "right"
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError, TypeError):
            log.exception("room.json could not be read")

    def arrange(self, want) -> bool:
        """{"pieces": [...], "side": "left" or "right"}; at most 6 pieces, each once. The chair and desk stay."""
        if not isinstance(want, dict):
            return False
        pieces, side = self.pieces, str(want.get("side") or self.side).lower()
        if isinstance(want.get("pieces"), list):
            pieces = list(dict.fromkeys(str(p).lower() for p in want["pieces"] if str(p).lower() in PIECES or str(p).lower() in self.made))
            if not {"chair", "desk"} <= {*pieces[:6]}:
                pieces = [p for p in pieces if p not in ("chair", "desk")][:4] + ["chair", "desk"]
            pieces = pieces[:6]
        if side not in ("left", "right") or (pieces, side) == (self.pieces, self.side):
            return False
        self.pieces, self.side = pieces, side
        self._save()
        log.info("Room: %s on the %s", ", ".join(pieces), side)
        return True

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"pieces": self.pieces, "side": self.side, "made": self.made}, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    # -- designing -------------------------------------------------------------------------------
    @staticmethod
    def rules() -> str:
        return ("pixels: 3 to 14 rows of equal length, 3 to 14 characters each, \".\" for nothing and these letters for colours: "
                + ", ".join(f"{c} {v}" for c, v in _PAL.items()) + "; it stands on the floor, about as high as you are at 11 rows")

    @staticmethod
    def _design(spec) -> tuple[str, dict] | None:
        """(name, design) if it's a proper one."""
        if not isinstance(spec, dict) or not isinstance(rows := spec.get("pixels"), list):
            return None
        name = " ".join(re.sub(r"[^a-z ]", "", str(spec.get("name") or "").lower()).split())[:24]
        rows = [str(r) for r in rows]
        if not name or name in PIECES or not 3 <= len(rows) <= 14 or not 3 <= len(rows[0]) <= 14 \
                or any(len(r) != len(rows[0]) or set(r) - {*_PAL, "."} for r in rows) or sum(c != "." for r in rows for c in r) < 5:
            return None
        use = str(spec.get("use") or "").lower()
        return name, {"pixels": rows, "use": use if use in USES else "inspect"}

    def make(self, spec) -> str:
        """Take in a piece it designed, and put it in the room if there's space. Returns its name, or ""."""
        if (good := self._design(spec)) is None or good[0] not in self.made and len(self.made) >= 12:
            return ""
        name, design = good
        self.made[name], self.version = design, self.version + 1
        if name not in self.pieces and len(self.pieces) < 6:
            self.pieces = [name, *self.pieces]
        self._save()
        log.info("Room: made a %s", name)
        return name

    def piece(self, name: str) -> tuple[list[str], float, float, int, str]:
        """A piece like those in PIECES, its own designs included."""
        if name in PIECES:
            return PIECES[name]
        rows, use = self.made[name]["pixels"], self.made[name]["use"]
        width = len(rows[0])
        if use == "rest":  # it sits on top, in the middle
            top = next((i for i, r in enumerate(rows) if r[width // 2] != "."), len(rows) - 1)
            return rows, width / 2, max(0, min(6, len(rows) - top - 1)), -1, use
        return rows, width + 4.5, 0, -1, use

    def prompt(self) -> str:
        return (f"\n\n# Your room\nA corner of the desktop with your furniture, on the {self.side}: {', '.join(self.pieces)}. "
                f"Available pieces: {', '.join([*PIECES, *self.made])} (six at most" + (f"; you designed the {', the '.join(self.made)}" if self.made else "") + "). It's drawn on the screen: moving around it is "
                "virtual and touches nothing real.")

    def layout(self) -> tuple[dict[str, float], int]:
        """Where each piece's left edge is, in cells, and the total width."""
        at, x = {}, 1.0
        for p in self.pieces:
            rows, stand, *_ = self.piece(p)
            width = len(rows[0])
            if stand < 0:  # it's used from the left, so leave room to stand there
                x += 5
            at[p] = x
            x += width + (4 if stand > width else 1.5)
        return at, round(x + 1)

    def draw(self, scale: int, books: int = 0, busy: bool = False, hour: int | None = None) -> np.ndarray:
        """The whole corner as premultiplied BGRA, the floor at its bottom edge."""
        hour = datetime.now().hour if hour is None else hour
        sky = "D" if hour >= 20 or hour < 5 else "P" if hour < 7 or hour >= 18 else "C"
        at, width = self.layout()
        out = np.zeros((18 * scale, width * scale, 4), np.uint8)
        for p in self.pieces:
            rows = [list(r) for r in self.piece(p)[0]]
            if p == "shelf":
                for i in range(min(books, 21)):
                    y0, x = 1 + 4 * (i // 7), 1 + i % 7
                    for y in range(y0 + (i * 5 % 3 == 0), y0 + 3):
                        rows[y][x] = _BOOKS[(i * 3 + i // 7) % len(_BOOKS)]
            colour = {**_PAL, "v": _PAL[sky], "s": "#BFEFE6" if busy else "#2B3A44"}
            if p == "lamp" and not (hour >= 18 or hour < 6):
                colour["Y"] = "#C9B98A"
            grid = [[colour.get(c) for c in r] for r in rows]
            got = Rig._picture(grid, scale)
            if got is None:
                continue
            pic, dx, dy = got
            x = round(at[p] * scale) + dx
            y = out.shape[0] - (len(rows) + _WALL.get(p, 0)) * scale + dy
            h, w = pic.shape[:2]
            y0, x0 = max(y, 0), max(x, 0)
            part = pic[y0 - y:min(h, out.shape[0] - y), x0 - x:min(w, out.shape[1] - x)]
            here = out[y0:y0 + part.shape[0], x0:x0 + part.shape[1]]
            here[:] = np.where(part[..., 3:] > 0, part, here)
        return out


class RoomView:
    """The window the corner is shown in."""

    def __init__(self, root: tk.Misc, room: Room) -> None:
        self.room = room
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.update_idletasks()
        self.hwnd = _user.GetAncestor(self.win.winfo_id(), 2)
        # no focus, not in Alt+Tab, clicks go to whatever is behind
        _user.SetWindowLongW(self.hwnd, -20, _user.GetWindowLongW(self.hwnd, -20) | 0x08000000 | 0x80 | 0x20)
        self.layer = LayeredWindow(self.hwnd)
        self.visible, self.rect, self.alpha = False, None, 0.0
        self.shown = None
        self.fading = False

    def place(self, scale: int, wa: tuple) -> None:
        w, h = self.room.layout()[1] * scale, 18 * scale
        left = wa[2] - w - 8 if self.room.side == "right" else wa[0] + 8
        self.rect = (left, wa[3] - h, left + w, wa[3])

    def spots(self, scale: int, wa: tuple) -> dict[str, tuple[float, float, int, str]]:
        """piece: (screen x to stand at, seat height in pixels, facing, what to do there)"""
        self.place(scale, wa)
        at, _ = self.room.layout()
        return {p: (self.rect[0] + (at[p] + s[1]) * scale, s[2] * scale, *s[3:]) for p in at for s in [self.room.piece(p)]}

    def update(self, scale: int, wa: tuple, books: int, busy: bool, cursor: tuple[int, int], under: int,
               home: bool = True) -> None:
        """Keep it in its corner, behind the mascot (window `under`): clear while the mascot is there, nearly gone
        near the cursor, and away completely once the mascot has left."""
        key = (tuple(self.room.pieces), self.room.version, self.room.side, scale, min(books, 21), busy, datetime.now().hour, tuple(wa))
        picture = None
        if key != self.shown or not self.visible:
            picture = self.room.draw(scale, books, busy)
            self.place(scale, wa)
            self.shown = key
        l, t, r, b = self.rect
        near = l - 60 < cursor[0] < r + 60 and t - 60 < cursor[1] < b + 10
        want = 0.0 if not home else 50.0 if near else 235.0
        self.fading = abs(want - self.alpha) >= 1
        if abs(want - self.alpha) < 1 and picture is None:
            return
        self.alpha += max(-30.0, min(30.0, want - self.alpha))
        if self.alpha < 1 and not home:
            return self.hide()
        self.layer._blend.alpha = int(self.alpha)
        self.layer.show(picture, l, t)
        if not self.visible:
            self.visible = True
            self.win.geometry(f"{r - l}x{b - t}+{l}+{t}")
            self.win.deiconify()
            self.restack(under)

    def restack(self, under: int) -> None:
        if self.visible:
            _user.SetWindowPos(self.hwnd, -1, 0, 0, 0, 0, 0x13)  # on top of other apps...
            _user.SetWindowPos(self.hwnd, under, 0, 0, 0, 0, 0x13)  # ...but behind the mascot

    def hide(self) -> None:
        if self.visible:
            self.visible, self.alpha, self.fading, self.shown = False, 0.0, False, None
            self.win.withdraw()
            self.layer.release()
