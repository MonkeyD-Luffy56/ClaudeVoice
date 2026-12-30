"""What the desk mascot's two round screens can show besides its eyes: a video, or Juniper herself visiting.

Each is a Show: next_frame(now) gives the next picture as (header line, pixel bytes) for the board's Z command, or
None when it's over. The board answers every frame with "z" once it's drawn, so a show never runs ahead of the
screens: a video drops frames to keep time with its sound (played on the PC by ffplay), and Juniper's walk goes
as fast as the screens can draw her.

The two screens sit side by side: one strip of "desk" pixels, the left screen at 0-239, a gap, the right screen
after it. Juniper walks along it from one eye to the other.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

SCREEN = 240
GAP = 40  # desk pixels between the two screens (they're a little apart)
VIDEO_TYPES = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv", ".gif", ".mpg", ".mpeg"}


def rgb565(img: np.ndarray) -> bytes:
    """H x W x 3 RGB, 0-255, to RGB565 with the high byte first (the board's format 0)."""
    a = img.astype(np.uint16)
    v = ((a[..., 0] >> 3) << 11) | ((a[..., 1] >> 2) << 5) | (a[..., 2] >> 3)
    return v.astype(">u2").tobytes()


def rgb332(img: np.ndarray) -> bytes:
    """The board's format 1: one byte a pixel, for Wi-Fi where every byte counts."""
    a = img.astype(np.uint16)
    return (((a[..., 0] >> 5) << 5) | ((a[..., 1] >> 5) << 2) | (a[..., 2] >> 6)).astype(np.uint8).tobytes()


def frame(img: np.ndarray, x_left: int, x_right: int, y: int, scale: int, small: bool, clear: bool = False,
          screens: int = 3) -> tuple[str, bytes]:
    h, w = img.shape[:2]
    fmt = 1 if small else 0
    data = rgb332(img) if small else rgb565(img)
    return f"Z{screens},{x_left},{x_right},{y},{w},{h},{fmt},{scale},{int(clear)}", data


class Show:
    kind = ""

    def next_frame(self, now: float) -> tuple[str, bytes] | None:
        raise NotImplementedError

    def stop(self) -> None:
        pass


# -- a video -------------------------------------------------------------------------------------------------
class VideoShow(Show):
    """A video file, the same picture on both screens (cropped to a square: the screens are round), its sound on
    the PC. small: over Wi-Fi, a smaller picture in one byte a pixel."""

    kind = "video"

    def __init__(self, path: Path, small: bool = False, sound: bool = True, opener=None, player=None) -> None:
        import cv2

        self.cv2, self.path, self.small = cv2, Path(path), small
        self.cap = (opener or cv2.VideoCapture)(str(path))
        if not self.cap.isOpened():
            raise OSError(f"can't open {self.path.name} as a video")
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 25.0
        if not 1 <= self.fps <= 120:
            self.fps = 25.0
        self.size, self.scale = (80, 3) if small else (120, 2)
        self.t0: float | None = None
        self.index = -1  # the last frame read
        self.sound = None
        self.want_sound, self.player = sound, player or _ffplay

    def next_frame(self, now: float) -> tuple[str, bytes] | None:
        if self.t0 is None:
            self.t0 = now
            if self.want_sound:
                self.sound = self.player(self.path)
        want = int((now - self.t0) * self.fps)
        img = None
        while self.index < want:  # behind: skip to the frame that's due now
            if self.index < want - 1:
                ok = self.cap.grab()
            else:
                ok, img = self.cap.read()
            if not ok:
                return None
            self.index += 1
        if img is None:  # ahead (the board's quick): the same frame isn't sent twice
            ok, img = self.cap.read()
            if not ok:
                return None
            self.index += 1
        return self._picture(img)

    def _picture(self, bgr: np.ndarray) -> tuple[str, bytes]:
        h, w = bgr.shape[:2]
        side = min(h, w)
        y0, x0 = (h - side) // 2, (w - side) // 2
        sq = self.cv2.resize(bgr[y0:y0 + side, x0:x0 + side], (self.size, self.size),
                             interpolation=self.cv2.INTER_AREA)
        pos = (SCREEN - self.size * self.scale) // 2
        return frame(sq[..., ::-1], pos, pos, pos, self.scale, self.small, clear=self.index <= 0)

    def stop(self) -> None:
        if self.sound is not None and self.sound.poll() is None:
            self.sound.terminate()  # only the player this show started
        self.sound = None
        self.cap.release()


def _ffplay(path: Path):
    exe = shutil.which("ffplay")
    if not exe:
        log.info("ffplay isn't installed: the desk video plays without sound")
        return None
    return subprocess.Popen([exe, "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


# -- Juniper visiting --------------------------------------------------------------------------------------
CELL = 3  # screen pixels... of the PC's 32-bit drawing per sprite cell; the board doubles them again
COLS, ROWS = (6, 32), (4, 23)  # the part of her 38 x 23 grid that's drawn (room to step without leaving a trail)
FEET_Y = 186  # where she stands on the round screens


class VisitShow(Show):
    """Juniper hops off the PC screen into the desk mascot: walks in on the left eye, has a look round, walks
    across to the right eye, waves, and walks off (back to the PC). state() gives her astate and emotion, so she
    talks and feels while she's there. leave() makes her head off early."""

    kind = "visit"

    def __init__(self, state=lambda: {}, side: int = -1, small: bool = False, linger: float = 6.0) -> None:
        from . import pixel32, sprites

        self.sprites, self.pixel32 = sprites, pixel32
        self.state, self.small = state, small
        self.w = (COLS[1] - COLS[0]) * CELL * 2  # on the board
        self.left_x = -self.w + 30 if side < 0 else 2 * SCREEN + GAP - 30  # where she comes in
        self.x = float(self.left_x)
        self.stops = [SCREEN // 2 - self.w // 2, SCREEN + GAP + SCREEN // 2 - self.w // 2]
        self.plan = [("walk", self.stops[0 if side < 0 else 1]), ("look", linger), ("walk", self.stops[1 if side < 0 else 0]),
                     ("wave", linger * 0.6), ("walk", 2 * SCREEN + GAP + 10 if side < 0 else -self.w - 10)]
        self.step, self.t0, self.last = 0, None, None
        self.cache: dict = {}
        self.going = False

    def leave(self) -> None:
        """Off she goes, the quickest way out."""
        if not self.going:
            self.going = True
            out = 2 * SCREEN + GAP + 10 if self.x > SCREEN else -self.w - 10
            self.plan, self.step = [("walk", out)], 0

    @property
    def exit_side(self) -> int:
        return 1 if self.x > SCREEN else -1

    def next_frame(self, now: float) -> tuple[str, bytes] | None:
        if self.t0 is None:
            self.t0 = self.last = self.phase_at = now
        dt, self.last = min(0.25, now - self.last), now
        if self.step >= len(self.plan):
            return None
        what, arg = self.plan[self.step]
        s = self.state() or {}
        pose = {"look": 0, "eyes": "open", "mouth": "", "arms": "out", "legs": "stand", "bob": 0}
        beat = int((now - self.t0) * 8)
        if what == "walk":
            d = arg - self.x
            go = (1 if d > 0 else -1) * min(abs(d), 75 * dt, 11)  # about 75 desk pixels a second, never a trail
            self.x += go
            pose.update(look=1 if d > 0 else -1, legs=("walk1", "stand", "walk2", "stand")[beat % 4],
                        arms=("swing1", "out", "swing2", "out")[beat % 4], bob=beat % 2)
            if abs(arg - self.x) < 0.5:
                self._next(now)
        elif what == "look":
            t = now - self.phase_at
            pose.update(look=(-1, 0, 1, 0)[int(t / 1.2) % 4], eyes="closed" if t % 2.7 < 0.15 else "open")
            if t > arg:
                self._next(now)
        elif what == "wave":
            pose.update(arms=("wave", "wave2")[beat // 2 % 2], mouth="smile", eyes="happy", look=0)
            if now - self.phase_at > arg:
                self._next(now)
        if s.get("astate") == "speaking":
            pose["mouth"] = ("open", "small")[beat // 2 % 2]
        elif s.get("astate") == "thinking":
            pose.update(look_y=-1, look=1)
        if s.get("emotion") in ("happy", "excited", "playful", "amused", "proud") and pose["eyes"] == "open":
            pose["eyes"] = "happy"
        return self._picture(pose)

    def _next(self, now: float) -> None:
        self.step, self.phase_at = self.step + 1, now

    def _picture(self, pose: dict) -> tuple[str, bytes]:
        key = tuple(sorted(pose.items()))
        img = self.cache.get(key)
        if img is None:
            grid = self.sprites.build_frame(eyes=pose["eyes"], look=pose["look"], mouth=pose["mouth"],
                                            arms=pose["arms"], legs=pose["legs"], bob=pose["bob"],
                                            look_y=pose.get("look_y", 0))
            grid = [row[COLS[0]:COLS[1]] for row in grid[ROWS[0]:ROWS[1]]]
            key_colour = "#FF00FE"
            pic = np.asarray(self.pixel32.render(grid, CELL, key_colour).convert("RGB")).copy()
            pic[(pic[..., 0] == 255) & (pic[..., 1] == 0) & (pic[..., 2] == 254)] = 0  # see-through: the black screen
            img = self.cache[key] = pic
        x = int(round(self.x))
        y = FEET_Y - (self.sprites.FEET - ROWS[0]) * CELL * 2
        on = (1 if x < SCREEN and x + self.w > 0 else 0) | (2 if x + self.w > SCREEN + GAP else 0)
        return frame(img, x, x - SCREEN - GAP, y, 2, self.small, screens=on or 1)
