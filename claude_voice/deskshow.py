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


def palette_sprite(img: np.ndarray, key=(255, 0, 254), most: int = 31) -> tuple[list[int], bytes]:
    """A small RGB picture as the board's sprite: up to `most` colours (RGB565) and one colour number a pixel,
    0 for see-through (the key colour). Rare shades are merged into the nearest kept colour."""
    flat = img.reshape(-1, 3).astype(int)
    see = (flat == key).all(axis=1)
    cols, inv, counts = np.unique(flat[~see], axis=0, return_inverse=True, return_counts=True)
    keep = np.argsort(-counts)[:most]
    kept = cols[keep]
    nearest = np.argmin(((cols[:, None, :] - kept[None, :, :]) ** 2).sum(axis=2), axis=1)  # each colour's stand-in
    idx = np.zeros(len(flat), np.uint8)
    idx[~see] = nearest[inv.reshape(-1)] + 1
    pal = [int(((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)) for r, g, b in kept]
    return pal, idx.tobytes()


class DeskWalker:
    """Juniper on the desk mascot's two screens, drawn by the board itself over its eyes (they stay where they
    are): her pose goes over once (Q), then only where she is (O), so she moves as smoothly as the board draws.

    She walks in from the side nearer the PC, wanders between the two screens (looking round, waving, the odd
    hop) and after a while walks off back to the PC. You can pick her up (grab/drag/drop) and drop her anywhere
    on them. While a web page is on the left screen (tab()), she stays on the bottom of the right one, walking
    between the two small eyes there.

    Desk pixels: the left screen is 0-239, a gap, the right screen 280-519."""

    kind = "visit"
    SCALE, TAB_SCALE = 4, 3
    FLOOR, TAB_FLOOR = 214, 216

    def __init__(self, state=lambda: {}, enter: int = -1, linger: float = 30.0, tab=lambda: False,
                 drop_at: tuple[float, float] | None = None, rng=None) -> None:
        import random

        from . import pixel32, sprites

        self.sprites, self.pixel32 = sprites, pixel32
        self.state, self.tab, self.linger = state, tab, linger
        self.rng = rng or random.Random()
        self.cols, self.rows = COLS[1] - COLS[0], ROWS[1] - ROWS[0]
        self.feet = self.sprites.FEET - ROWS[0] + 1  # cells from her top to under her feet
        self.sc = self.SCALE
        self.enter = enter
        self.x = -self.w + 2.0 if enter < 0 else self.right_end - 2.0  # her left edge, desk pixels
        self.y = float(self.floor)  # under her feet
        self.vy, self.mode = 0.0, "walk"  # walk, idle, wave, hop, held, fall, out
        self.target = self._spot()
        self.t0 = self.phase_at = self.last = None
        self.until = 0.0
        self.going = False
        self.cache: dict = {}
        self.pose_key = None
        if drop_at is not None:  # dropped on it from the PC screen
            self.x, self.y = drop_at[0] - self.w / 2, drop_at[1] + self.feet * self.sc / 2
            self.mode, self.vy = "fall", 0.0

    # -- where things are --
    @property
    def w(self) -> int:
        return self.cols * self.sc

    @property
    def right_end(self) -> int:
        return 2 * SCREEN + GAP

    @property
    def floor(self) -> int:
        return self.TAB_FLOOR if self.tab() else self.FLOOR

    def _range(self) -> tuple[float, float]:
        """Where her left edge can go."""
        if self.tab():  # under the right screen's two small eyes (centres 78 and 162 on it)
            return SCREEN + GAP + 78 - self.w / 2, SCREEN + GAP + 162 - self.w / 2
        return 6.0, self.right_end - self.w - 6.0

    def _spot(self) -> float:
        lo, hi = self._range()
        for _ in range(8):
            x = self.rng.uniform(lo, hi)
            mid = x + self.w / 2
            if not SCREEN - 10 < mid < SCREEN + GAP + 10:  # not stood in the gap between the screens
                return x
        return lo

    @property
    def exit_side(self) -> int:
        return self.enter

    def hit(self, x: float, y: float) -> bool:
        """Is desk pixel x, y on her (with a little room)?"""
        top = self.y - self.feet * self.sc
        return self.x - 6 <= x <= self.x + self.w + 6 and top - 6 <= y <= self.y + 6

    # -- you --
    def grab(self, x: float, y: float) -> None:
        self.mode, self.vy = "held", 0.0
        self.drag(x, y)

    def drag(self, x: float, y: float) -> None:
        if self.mode == "held":
            self.x, self.y = x - self.w / 2, y + self.feet * self.sc * 0.6  # held by the head

    def drop(self) -> None:
        if self.mode == "held":
            self.mode, self.vy = "fall", 0.0

    def leave(self) -> None:
        """Off she goes, back to the PC."""
        if not self.going:
            self.going = True
            if self.mode not in ("held", "fall"):
                self.mode = "walk"
            self.target = -self.w - 12 if self.enter < 0 else self.right_end + 12

    # -- each frame --
    def tick(self, now: float) -> bool:
        """Move her on; False once she's gone."""
        if self.t0 is None:
            self.t0 = self.phase_at = self.last = now
            self.until = now + self.linger
        dt, self.last = min(0.1, now - self.last), now
        self.sc = self.TAB_SCALE if self.tab() else self.SCALE
        if self.tab():
            self.until = max(self.until, now + 5)  # with the page up she stays, then lingers a little
        if not self.going and now > self.until and self.mode not in ("held", "fall"):
            self.leave()
        if self.mode == "fall":
            self.vy += 900 * dt
            self.y += self.vy * dt
            if self.y >= self.floor:
                self.y, self.vy = float(self.floor), 0.0
                self._next(now, "idle", 1.2)
        elif self.mode == "hop":
            self.vy += 900 * dt
            self.y += self.vy * dt
            if self.y >= self.floor:
                self.y = float(self.floor)
                self._next(now, "idle", 0.8)
        elif self.mode == "walk":
            d = self.target - self.x
            self.x += (1 if d > 0 else -1) * min(abs(d), 70 * dt)  # 70 desk pixels a second
            self.y += (self.floor - self.y) * min(1.0, 8 * dt)  # (the floor moves when a page opens)
            if abs(self.target - self.x) < 0.5:
                if self.going:
                    return False
                r = self.rng.random()
                self._next(now, "wave" if r < 0.2 else "hop" if r < 0.3 else "idle", self.rng.uniform(1.5, 4))
                if self.mode == "hop":
                    self.vy = -260.0
        elif self.mode in ("idle", "wave") and now - self.phase_at > self.hold:
            self.mode, self.target = "walk", self._spot()
        if not self.going and self.mode == "walk":
            lo, hi = self._range()
            if not lo - 1 <= self.target <= hi + 1:  # a page opened (or closed): somewhere that fits now
                self.target = self._spot()
        return True

    def _next(self, now: float, mode: str, hold: float) -> None:
        self.mode, self.phase_at, self.hold = mode, now, hold

    def placements(self) -> list[tuple[int, int, int, int] | None]:
        """Where she is on each screen: (x, y of her top-left, scale, flip) or None."""
        x, top = int(round(self.x)), int(round(self.y - self.feet * self.sc))
        out = []
        for s, left in ((0, 0), (1, SCREEN + GAP)):
            on = x - left < SCREEN and x - left + self.w > 0
            out.append((x - left, top, self.sc, 0) if on and not (self.tab() and s == 0) else None)
        return out

    def sprite(self, now: float) -> tuple[tuple, list[int], bytes]:
        """Her pose now: (key, palette, colour numbers), 26 x 19 cells."""
        s = self.state() or {}
        beat = int((now - (self.t0 or now)) * 8)
        facing = 1 if self.target > self.x else -1
        pose = {"look": facing if self.mode == "walk" else 0, "eyes": "open", "mouth": "", "arms": "out",
                "legs": "stand", "bob": 0, "look_y": 0}
        if self.mode == "walk":
            pose.update(legs=("walk1", "stand", "walk2", "stand")[beat % 4], arms=("swing1", "out", "swing2", "out")[beat % 4],
                        bob=beat % 2)
        elif self.mode == "held":
            pose.update(legs="dangle", arms=("flail1", "flail2")[beat // 2 % 2], eyes="wide")
        elif self.mode in ("fall", "hop"):
            pose.update(legs="jump", arms="up")
        elif self.mode == "wave":
            pose.update(arms=("wave", "wave2")[beat // 2 % 2], mouth="smile", eyes="happy")
        else:
            t = now - self.phase_at
            pose.update(look=(-1, 0, 1, 0)[int(t / 1.2) % 4], eyes="closed" if t % 2.7 < 0.15 else "open")
        if s.get("astate") == "speaking":
            pose["mouth"] = ("open", "small")[beat // 2 % 2]
        elif s.get("astate") == "thinking" and self.mode != "held":
            pose.update(look_y=-1)
        if s.get("emotion") in ("happy", "excited", "playful", "amused", "proud") and pose["eyes"] == "open":
            pose["eyes"] = "happy"
        key = tuple(sorted(pose.items()))
        got = self.cache.get(key)
        if got is None:
            grid = self.sprites.build_frame(eyes=pose["eyes"], look=pose["look"], mouth=pose["mouth"], arms=pose["arms"],
                                            legs=pose["legs"], bob=pose["bob"], look_y=pose["look_y"])
            grid = [row[COLS[0]:COLS[1]] for row in grid[ROWS[0]:ROWS[1]]]
            img = np.asarray(self.pixel32.render(grid, 1, "#FF00FE").convert("RGB"))
            got = self.cache[key] = palette_sprite(img)
        return (key, *got)

    def stop(self) -> None:
        pass
