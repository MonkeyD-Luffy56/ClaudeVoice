"""The mascot's hand-drawn animation (the user's own art, assets/mascot/anim/*.webp).

Every mood is a strip of square frames played at 6 fps. The strips weren't all drawn at the same
size (the newer loops are bigger), so each loop is scaled to the same body size as "Normal" and
stood on the same ground line; switching moods never changes the mascot's size or position.
`_poof` is a cloud for switching moods: the old pose squashes into it, the new one pops out.
Frames are scaled once and flattened onto the window's transparent key colour with crisp edges
(the window can't do partial transparency).
"""

from __future__ import annotations

import collections
import json
import math

import cv2
import numpy as np
from PIL import Image, ImageTk

from . import config

DIR = config.ROOT / "assets" / "mascot" / "anim"
FPS = 6  # the drawings
POOF_FPS = 12  # the cloud, so a mood switch stays snappy
BODY = 222  # source pixels of "Normal" that make up height_px on screen

# the app's poses -> (strip, frames that loop, frames played once before the loop)
POSES: dict[str, tuple[str, tuple[int, int] | None, tuple[int, int] | None]] = {
    "normal": ("Normal", None, None), "idle": ("Idle", None, None), "happy": ("Happy", None, None),
    "excited": ("Excited", None, None), "sad": ("Sad", None, None), "crying": ("Crying", None, None),
    "angry": ("Angry", None, None), "annoyed": ("Annoyed", None, None), "bored": ("Annoyed", None, None),
    "confused": ("Confused", None, None), "surprised": ("Surprised", None, None),
    "shocked": ("Shocked", None, None), "thinking": ("Thinking", None, None),
    "pouting": ("Pouting", None, None), "shy": ("Shy", None, None), "embarrassed": ("Embarrassed", None, None),
    "hurt": ("Hurt", None, None), "scared": ("Scared", None, None), "determined": ("Determined", None, None),
    "waving": ("Waving", None, None), "pointing": ("Pointing", None, None), "walking": ("Walking", None, None),
    "running": ("Running", None, None), "jumping": ("Jumping", None, None),
    "falling": ("Falling", (0, 4), None),  # the in-air part, held until it lands
    "dizzy": ("Dizzy", None, None), "ko": ("Dead", None, None),
    "sleepy": ("DozingOff", (0, 5), None), "tired": ("DozingOff", (1, 6), None),
    "sleeping": ("DozingOff", (9, 12), (0, 9)),  # nods off once, then sleeps (bubble, zzz)
}
LYING = ("sleeping", "dizzy", "ko", "falling")
_LYING_FILES = ("Dead", "Dizzy", "Falling")
_OLD_ART = ("Confused", "Determined", "Embarrassed", "Hurt", "Jumping", "Pointing", "Pouting", "Scared",
            "Shocked", "Shy", "Surprised", "Thinking", "Waving", "Dead", "Dizzy", "Falling")


def available() -> bool:
    if not (DIR / "counts.json").exists():
        return False
    return all((DIR / f"{f}.webp").exists() for f, _, _ in POSES.values())


def _measure(strip: np.ndarray, n: int) -> tuple[float, float]:
    """Median body area and the median line its feet stand on, over a strip's frames."""
    fw = strip.shape[1] // n
    areas, bottoms = [], []
    for i in range(n):
        m = (strip[:, i * fw:(i + 1) * fw, 3] > 128).astype(np.uint8)
        k, _, st, _ = cv2.connectedComponentsWithStats(m)
        if k > 1:
            b = 1 + st[1:, cv2.CC_STAT_AREA].argmax()
            areas.append(st[b, cv2.CC_STAT_AREA])
            bottoms.append(st[b, cv2.CC_STAT_TOP] + st[b, cv2.CC_STAT_HEIGHT])
    return float(np.median(areas)), float(np.median(bottoms))


class Stickers:
    def __init__(self, height_px: int, key: str) -> None:
        self.key = np.array([int(key[i:i + 2], 16) for i in (1, 3, 5)], np.float32)
        counts = json.loads((DIR / "counts.json").read_text(encoding="utf-8"))
        files = sorted({f for f, _, _ in POSES.values()}) + ["_poof"]
        raw = {f: (np.asarray(Image.open(DIR / f"{f}.webp").convert("RGBA")), int(counts[f])) for f in files}
        fs = raw["Normal"][0].shape[0]  # square frames
        k = height_px / BODY
        ref_area, _ = _measure(*raw["Normal"])
        # the older loops were drawn smaller: one factor for all of them, from the standing/sitting ones
        olds = [math.sqrt(ref_area / _measure(*raw[f])[0]) for f in _OLD_ART if f not in _LYING_FILES]
        self.old_factor = min(max(float(np.median(olds)), 1.0), 1.5)
        self.size = round(fs * k * 1.45)  # one canvas for everything, with room for the biggest pose
        self.cw = self.ch = self.size
        self.fx, self.fy = self.size / 2, self.size - round(0.1 * self.size)  # feet in the canvas
        self.fy_from_bottom = self.size - self.fy
        self.frames: dict[str, list[np.ndarray]] = {}
        self.count: dict[str, int] = {}
        for f, (strip, n) in raw.items():
            if f == "_poof":
                s, ground = k * 1.1, fs * 0.91
            else:
                s = k * (self.old_factor if f in _OLD_ART else 1.0)
                ground = _measure(strip, n)[1]
            fw = strip.shape[1] // n
            # scale about the feet and put every frame on the shared canvas, feet on the shared spot
            m = np.float32([[s, 0, self.fx - fw / 2 * s], [0, s, self.fy - ground * s]])
            out = []
            for i in range(n):
                fr = strip[:, i * fw:(i + 1) * fw].astype(np.float32)
                fr[..., :3] *= fr[..., 3:4] / 255.0  # premultiplied: clean edges when scaled
                out.append(cv2.warpAffine(fr, m, (self.size, self.size), flags=cv2.INTER_AREA,
                                          borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0)))
            self.frames[f] = out
            self.count[f] = n
        self.top: dict[str, int] = {}  # how high above the feet each pose reaches (for the bubble)
        for p, (f, _, _) in POSES.items():
            al = np.stack([fr[..., 3] for fr in self.frames[f]]).max(0)
            ys = np.nonzero(al.max(1) > 128)[0]
            self.top[p] = int(self.fy - ys.min()) if len(ys) else int(self.fy)
        self.cache: collections.OrderedDict[tuple, ImageTk.PhotoImage] = collections.OrderedDict()

    def index(self, pose: str, t: float) -> int:
        """Which drawing of the pose's strip to show, t seconds into it."""
        f, loop, intro = POSES.get(pose, POSES["normal"])
        step = int(t * FPS)
        if intro:
            if step < intro[1] - intro[0]:
                return intro[0] + step
            step -= intro[1] - intro[0]
        a, b = loop or (0, self.count[f])
        return a + step % (b - a)

    def loop_len(self, pose: str) -> int:
        f, loop, _ = POSES.get(pose, POSES["normal"])
        return (loop[1] - loop[0]) if loop else self.count[f]

    def image(self, pose: str, i: int, flip: bool = False, sx: float = 1.0, sy: float = 1.0,
              poof: int = -1) -> ImageTk.PhotoImage:
        key = (pose, i, flip, round(sx, 2), round(sy, 2), poof)
        img = self.cache.get(key)
        if img is None:
            img = ImageTk.PhotoImage(self.flat(*key))
            self.cache[key] = img
            if len(self.cache) > 600:
                self.cache.popitem(last=False)
        else:
            self.cache.move_to_end(key)
        return img

    def flat(self, pose: str, i: int, flip: bool = False, sx: float = 1.0, sy: float = 1.0,
             poof: int = -1) -> Image.Image:
        """Drawing i of the pose's strip (squashed about the feet, mirrored, under a poof frame),
        crisp-edged on the key colour."""
        f = POSES.get(pose, POSES["normal"])[0]
        out = self.frames[f][i % self.count[f]]
        if flip:
            out = np.ascontiguousarray(out[:, ::-1])
        if sx != 1.0 or sy != 1.0:
            m = np.float32([[sx, 0, self.fx * (1 - sx)], [0, sy, self.fy * (1 - sy)]])
            out = cv2.warpAffine(out, m, (self.size, self.size), flags=cv2.INTER_LINEAR,
                                 borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
        if poof >= 0:
            p = self.frames["_poof"][poof % self.count["_poof"]]
            out = p + out * (1 - p[..., 3:4] / 255.0)
        alpha = out[..., 3:4] / 255.0
        rgb = np.where(alpha > 0, out[..., :3] / np.maximum(alpha, 1e-3), 0)
        frame = np.empty(rgb.shape, np.float32)
        frame[:] = self.key
        keep = alpha[..., 0] >= 0.5  # faint bits (fading puffs, the soft floor shadow) vanish
        frame[keep] = rgb[keep]
        return Image.fromarray(np.clip(frame, 0, 255).astype(np.uint8), "RGB")
