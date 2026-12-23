"""Smooth animation for the pixel critter.

app.Mascot still decides *what* the critter does by naming a pose (eyes, arms, legs, body, prop...).
The rig turns that pose into numbers (where each hand, foot and eye should be) and springs towards them,
so nothing ever snaps from one pose to the next. draw() paints the result in the 32-bit style at any
in-between position, with soft edges. All positions are in grid cells, as in sprites.py.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from . import pixel32, sprites
from .sprites import H, PT, PX, W

SS = 2  # drawn at twice the size, then shrunk: soft edges
MAX_U = 20  # pixels per cell while drawing, at most: big mascots are enlarged from this, to stay fast
_KEY = "#FF00FE"


def _bgr(c: str) -> tuple[int, int, int]:
    return int(c[5:7], 16), int(c[3:5], 16), int(c[1:3], 16)


_OUTLINE, _EYE, _MOUTH, _SHINE, _TONGUE = map(
    _bgr, ("#3B1C12", sprites.EYE, sprites.MOUTH, sprites.SHINE, sprites.TONGUE))
_BODY, _SHADE, _CHEEK = (np.float32(_bgr(c)) for c in (sprites.BODY, sprites.SHADE, sprites.CHEEK))

# what springs, how fast (omega) and how bouncy (zeta < 1 overshoots a little)
_PARTS = [
    ("top", 30, .6), ("bottom", 30, .7), ("left", 30, .6), ("right", 30, .6), ("dy", 24, .75),
    *((f"leg{i}", 42, .9) for i in range(4)),
    *((f"{s}{p}", 27, .68) for s in "lr" for p in ("ex", "ey", "hx", "hy", "th", "ax", "ay")),
    ("look", 26, .9), ("ey", 26, .9), ("my", 26, .9),
    *((f"{s}{p}", 55, 1) for s in ("eyel_", "eyer_") for p in "xywh"),
    ("mw", 50, 1), ("mh", 50, 1), ("lean", 14, .55), ("cheek", 12, 1), ("cover", 26, .9), ("walk", 14, 1),
]
_AT = {name: i for i, (name, _, _) in enumerate(_PARTS)}
assert len(_AT) == len(_PARTS), "two parts share a name"
_OMEGA = np.array([w for _, w, _ in _PARTS], float)
_ZETA = np.array([z for _, _, z in _PARTS], float)
_EYE_PARTS = tuple(s + p for s in ("eyel_", "eyer_") for p in "xywh")

# arm: elbow, hand (cells outwards from the body's edge, down from arm height), thickness
_ARM = {
    "mid": (.6, 1, 1.15, 1, 1.9), "up": (.6, -1.3, 1.5, -3.2, 1.3), "high": (.6, -.2, 1.5, -1.3, 1.3),
    "low": (.3, .9, .6, 2.3, 1.2), "far": (1.2, .75, 2.5, .6, 1.3), "hip": (1.5, 1.2, .2, 2.6, 1.1),
    "cover": (.5, -.2, .1, -.5, 1.3),
}
# eyes that are plain blocks: (x, y, w, h) from the eye's cell, left and right
_EYES = {
    "open": ((0, 0, 1, 2), (0, 0, 1, 2)), "wide": ((-1, 0, 2, 2), (0, 0, 2, 2)),
    "sparkle": ((-1, 0, 2, 2), (0, 0, 2, 2)), "closed": ((-1, 1.1, 2, .8), (0, 1.1, 2, .8)),
    "half": ((0, 1, 1, 1), (0, 1, 1, 1)), "squint": ((-1, .55, 2, 1), (0, .55, 2, 1)),
    "skeptic": ((-1, -.3, 2, 2.3), (0, .7, 2, 1)), "wink": ((0, 0, 1, 2), (0, 1.1, 2, .8)),
}
# eyes drawn from several blocks
_EYE_ART = {
    "happy": [((-1, 1), (0, 0), (1, 1))] * 2,
    "sad": [((0, 0), (0, 1), (-1, 1), (1, -1)), ((0, 0), (0, 1), (1, 1), (-1, -1))],
    "angry": [((-1, -1), (0, 0), (0, 1)), ((1, -1), (0, 0), (0, 1))],
    "laugh": [((-1, 0), (0, 1), (-1, 2)), ((1, 0), (0, 1), (1, 2))],
    "x": [((-1, 0), (1, 0), (0, 1), (-1, 2), (1, 2))] * 2,
}
_MOUTH_ART = {
    "smile": ((-1, -1), (0, 0), (1, 0), (2, -1)), "frown": ((-1, 0), (0, -1), (1, -1), (2, 0)),
    "grin": ((-1, -1), (0, -1), (1, -1), (2, -1), (0, 0), (1, 0)), "tongue": ((-1, -1), (0, 0), (1, 0), (2, -1)),
    "wobble": ((-1, 0), (0, -1), (1, 0), (2, -1)),
}
_LEG_X = (5, 7, 10, 12)
_HEAD = ("question", "dots", "spark", "bulb", "partyhat", "nightcap", "headphones")
_FACE = ("sunglasses", "spyglass")
# props with moving pieces, animated by time instead of by frames
_MOVING = ("yoyo", "plane", "bubbles", "kite", "watering", "bat", "headphones")
_ART = {
    "yoyo": ["RR", "RR"], "plane": ["L....", ".LWWW", "L...."], "bubble": [".C.", "C.C", ".C."], "wand": ["C", "S"],
    "kite": ["..R..", ".RYR.", "RYGYR", ".RYR.", "..R..", "..M..", ".M...", "..M.."],
    "can": [".SSS...", "SSSSS.S", "SSSSSS.", ".SSS..."], "drop": ["C"], "flower": [".R.", "RYR", ".R."],
    "bat": ["KKTTTTT", "KKTTTTT"], "ball": ["RR", "RR"], "note": ["..KK", "..K.", "..K.", "KKK.", "KKK."],
}


def _smooth(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def _anchor(prop: str) -> str:
    """What a prop hangs on: head, face, chest, lhand or hand."""
    if prop in _HEAD:
        return "head"
    if prop in _FACE:
        return "face"
    return sprites.PROPS[prop][0] if prop in sprites.PROPS else "hand"


class Rig:
    def __init__(self) -> None:
        self.p: np.ndarray | None = None  # positions now
        self.v = np.zeros(len(_PARTS))
        self.eyes, self.eye_open = "open", 1.0  # the eye shape on show; 0 = squeezed shut while it changes
        self.mouth, self.mouth_open = "", 1.0
        self.phase = 0.0  # walk cycle, 0..1
        self.dir = 1
        self.prop, self.prop_size, self.prop_v, self.prop_t = "", 0.0, 0.0, 0.0
        self.art_now: tuple | None = None  # the prop's drawing, and the one it is fading from
        self.art_old: tuple | None = None
        self.art_fade = 1.0
        self.sprites: dict = {}
        self.scale = 0
        self.drawn = None  # what the last picture showed
        self.moving = False  # still on its way to the pose

    # -- motion ---------------------------------------------------------------------------------
    def _target(self, f: dict, walking: bool, lean: float) -> np.ndarray:
        top, bottom, left, right = sprites._BODIES[f["body"]]
        legs = sprites._LEGS.get(f["legs"], {})
        look_y = -1 if f["eyes"] == "up" else f["look_y"]
        ey = min(max(top + 2 + look_y, top + 1), bottom - 2)
        kinds = sprites._ARMS.get(f["arms"], sprites._ARMS["out"])
        t = dict(top=top, bottom=bottom + 1, left=left, right=right + 1,
                 dy=(2 if f["legs"] in ("sit", "hang1", "hang2") else 0) + f["bob"],
                 look=f["look"], ey=ey - top, my=min(ey + 3, bottom) - top, lean=lean,
                 cheek=1.0 if f.get("blush") or f["eyes"] == "happy" else 0.0,
                 cover=1.0 if f["arms"] == "cover" else 0.0, walk=1.0 if walking else 0.0,
                 mw=2, mh={"small": 1, "open": 2}.get(f["mouth"], 0))
        for i, x in enumerate(_LEG_X):
            t[f"leg{i}"] = max(legs[x]) + 1 if x in legs else 10
        for s, side, kind, edge in (("l", -1, kinds[0], left), ("r", 1, kinds[1], right)):
            for part, value in zip(("ex", "ey", "hx", "hy", "th"), _ARM[kind]):
                t[s + part] = value
            hand = sprites._hand(kind, side, edge, 0)  # the cell props are held at
            t[s + "ax"], t[s + "ay"] = hand[0] - edge, hand[1]
        for s, box in zip(("eyel_", "eyer_"), _EYES.get(f["eyes"], _EYES["open"])):
            for part, value in zip("xywh", box):
                t[s + part] = value
        return np.array([t[name] for name, _, _ in _PARTS], float)

    def update(self, f: dict, dt: float, moved: float = 0.0, walking: bool = False, lean: float = 0.0) -> None:
        """Move on by dt seconds towards pose f. moved = cells walked since last time (signed)."""
        target = self._target(f, walking, lean)
        if self.p is None:
            self.p = target.copy()
        before = self.eyes, self.mouth, self.prop
        if dt > 0.04 and np.abs(target - self.p).max() > 1.2:  # a new pose after a slow frame: start gently, don't jump
            dt = 1 / 60
        n = max(1, math.ceil(dt * 240))
        h = dt / n
        for _ in range(n):
            self.v += h * (_OMEGA * _OMEGA * (target - self.p) - 2 * _ZETA * _OMEGA * self.v)
            self.p += h * self.v
        if walking:
            self.phase = (self.phase + abs(moved) / 3.6) % 1.0
            self.dir = 1 if moved > 0 else -1 if moved < 0 else self.dir

        def swap(shown: str, opened: float, want: str, snap: tuple) -> tuple[str, float]:
            """Change shape the way cartoons do: squeeze shut, then open as the new shape."""
            if shown == want:
                return shown, min(1.0, opened + dt / 0.07)
            opened -= dt / 0.045
            if opened > 0:
                return shown, opened
            for name in snap:  # the blocks start in place, not sliding in from an old shape
                self.p[_AT[name]], self.v[_AT[name]] = target[_AT[name]], 0.0
            return want, 0.15

        want = "open" if f["eyes"] == "up" else f["eyes"]
        if want in _EYES and self.eyes in _EYES:  # blocks can change size without closing
            self.eyes, self.eye_open = want, min(1.0, self.eye_open + dt / 0.07)
        else:
            self.eyes, self.eye_open = swap(self.eyes, self.eye_open, want, _EYE_PARTS if want in _EYES else ())
        want = f["mouth"] if f["mouth"] in _MOUTH_ART else ""
        self.mouth, self.mouth_open = swap(self.mouth, self.mouth_open, want, () if want else ("mw", "mh"))
        self._update_prop(f, dt)
        # breathing and small drifts don't count: they look the same at 10 frames a second
        self.moving = bool(np.abs(self.v).max() > 2.2 or np.abs(target - self.p).max() > .5
                           or before != (self.eyes, self.mouth, self.prop) or min(self.eye_open, self.mouth_open) < 1
                           or f["prop"] != self.prop or self.prop and (abs(1 - self.prop_size) > .03 or self.art_fade < 1))

    @property
    def playing(self) -> bool:
        """Holding something with moving pieces."""
        return self.prop in _MOVING

    def _update_prop(self, f: dict, dt: float) -> None:
        want = f["prop"]
        self.prop_t += dt
        if want != self.prop:  # put the old one away, then take out the new one
            self.prop_size -= dt / 0.09
            if self.prop_size > 0 and self.prop:
                return
            self.prop, self.prop_size, self.prop_v, self.prop_t = want, 0.0, 0.0, 0.0
            self.art_now = self.art_old = None
        if not self.prop:
            return
        n = max(1, math.ceil(dt * 240))
        for _ in range(n):  # pops out with a little bounce
            self.prop_v += dt / n * (900 * (1 - self.prop_size) - 36 * self.prop_v)
            self.prop_size += dt / n * self.prop_v
        art = (self.prop, 0 if self.prop in _MOVING else f["pframe"], f["body"], f["arms"], f["look"], f["look_y"])
        if art != self.art_now:
            if self.art_now is not None and art[1] != self.art_now[1]:
                self.art_old, self.art_fade = self.art_now, 0.0
            self.art_now = art
        self.art_fade = min(1.0, self.art_fade + dt / 0.11)

    # -- pictures of props ------------------------------------------------------------------------
    @staticmethod
    def _picture(grid: list, u: int) -> tuple[np.ndarray, int, int] | None:
        """A small grid of colours as premultiplied BGRA, cropped, with its corner in pixels."""
        rows = [y for y, r in enumerate(grid) if any(r)]
        cols = [x for x in range(len(grid[0])) if any(r[x] for r in grid)]
        if not rows:
            return None
        blank = [None] * (cols[-1] - cols[0] + 3)  # one empty cell around it, for the outline
        crop = [blank] + [[None, *r[cols[0]:cols[-1] + 1], None] for r in grid[rows[0]:rows[-1] + 1]] + [blank]
        rgb = np.asarray(pixel32.render(crop, u, _KEY))
        seen = (rgb != pixel32._rgb(_KEY)).any(2)
        out = np.zeros((*seen.shape, 4), np.uint8)
        out[seen, :3], out[seen, 3] = rgb[..., ::-1][seen], 255
        return out, (cols[0] - 1) * u, (rows[0] - 1) * u

    def _prop_picture(self, art: tuple, u: int):
        """The prop as sprites.py draws it for this pose, plus the point it hangs on (in cells)."""
        if art not in self.sprites:
            if len(self.sprites) > 250:
                self.sprites.clear()
            prop, frame, body, arms, look, look_y = art
            grid: list = [[None] * W for _ in range(H)]

            def px(x: int, y: int, colour: str, moves: bool = True) -> None:
                if 0 <= x + PX < W and 0 <= y + PT < H:
                    grid[y + PT][x + PX] = colour

            top, bottom, left, right = sprites._BODIES[body]
            ay, ey = top + 3, min(max(top + 2 + look_y, top + 1), bottom - 2)
            lk, rk = sprites._ARMS.get(arms, sprites._ARMS["out"])
            sprites._draw_prop(px, prop, frame, top, bottom, left, right, ay, ey,
                               left + 2 + look, right - 2 + look, lk, rk)
            middle = (left + right + 1) / 2
            hang = {"head": (middle, top), "face": (middle + look, ey), "chest": (middle, ay),
                    "lhand": sprites._hand(lk, -1, left, ay), "hand": sprites._hand(rk, 1, right, ay)}[_anchor(prop)]
            self.sprites[art] = self._picture(grid, u), hang
        return self.sprites[art]

    def _piece(self, name: str, u: int) -> np.ndarray:
        if name not in self.sprites:
            self.sprites[name] = self._picture([[sprites._PAL.get(c) for c in row] for row in _ART[name]], u)
        return self.sprites[name][0]

    @staticmethod
    def _paste(img: np.ndarray, pic: np.ndarray, x: float, y: float, size: float = 1.0, angle: float = 0.0,
               pivot: tuple[float, float] | None = None, alpha: float = 1.0) -> None:
        """Blend pic over img with its pivot (default: middle) at pixel (x, y)."""
        if size <= 0.02 or alpha <= 0.01:
            return
        h, w = pic.shape[:2]
        cx, cy = pivot or (w / 2, h / 2)
        if abs(size - 1) < 0.004 and abs(angle) < 0.2:
            x0, y0 = round(x - cx), round(y - cy)  # as it is: stays perfectly crisp
        else:
            reach = math.ceil(math.hypot(max(cx, w - cx), max(cy, h - cy)) * size) + 2
            m = cv2.getRotationMatrix2D((cx - .5, cy - .5), -angle, size)
            fx, fy = math.floor(x), math.floor(y)
            m[0, 2] += reach + (x - fx) - cx
            m[1, 2] += reach + (y - fy) - cy
            pic = cv2.warpAffine(pic, m, (2 * reach, 2 * reach), flags=cv2.INTER_LINEAR)
            x0, y0, w, h = fx - reach, fy - reach, 2 * reach, 2 * reach
        a, b, c, d = max(x0, 0), max(y0, 0), min(x0 + w, img.shape[1]), min(y0 + h, img.shape[0])
        if a >= c or b >= d:
            return
        src = pic[b - y0:d - y0, a - x0:c - x0].astype(np.float32) * np.float32(alpha)
        dst = img[b:d, a:c]
        dst[:] = np.clip(src + dst * (1 - src[..., 3:] / 255), 0, 255).astype(np.uint8)

    # -- drawing ----------------------------------------------------------------------------------
    def draw(self, scale: int, fx: float = 0.0, fy: float = 0.0) -> np.ndarray | None:
        """The critter now, as premultiplied BGRA (H*scale, W*scale), shifted by a fraction of a pixel.
        None if it would look the same as last time."""
        if scale != self.scale:
            self.scale = scale
            self.sprites.clear()
        u = min(scale * SS, MAX_U)  # pixels per cell while drawing
        ox, oy = round(fx * u / scale), round(fy * u / scale)
        busy = self.prop and (self.prop in _MOVING or self.art_fade < 1)
        state = (np.round(self.p * u).astype(np.int32).tobytes(), self.eyes, round(self.eye_open, 2), self.mouth,
                 round(self.mouth_open, 2), round(self.phase * 60), self.dir, self.prop, round(self.prop_size * 50),
                 self.art_now, self.prop_t if busy else 0, scale, ox, oy)
        if state == self.drawn:
            return None
        self.drawn = state
        g = dict(zip(_AT, self.p.tolist()))
        img = self._critter(g, u, ox, oy)
        if self.prop and self.art_now:
            self._props(img, g, u, ox, oy)
        return cv2.resize(img, (W * scale, H * scale), interpolation=cv2.INTER_AREA if u > scale else cv2.INTER_LINEAR)

    def _critter(self, g: dict, u: int, ox: int, oy: int) -> np.ndarray:
        # walking: each foot plants, slides back under the body, lifts and swings forward again
        walk = min(1.0, max(0.0, g["walk"]))
        feet = []
        for i in range(4):
            c = (self.phase + (0.5 if i in (1, 3) else 0.0)) % 1.0
            if c < 0.5:
                dx, lift = 1 - 4 * c, 0.0
            else:
                s = (c - 0.5) * 2
                dx, lift = 2 * _smooth(s) - 1, math.sin(math.pi * s)
            feet.append((dx * 0.7 * self.dir * walk, lift * walk))
        swing = math.sin(2 * math.pi * self.phase) * walk
        dy = g["dy"] - 0.38 * walk * (1 - math.cos(4 * math.pi * self.phase)) / 2
        lean = g["lean"]
        top, bottom, left, right = g["top"] + dy, g["bottom"] + dy, g["left"], g["right"]
        g.update(top=top, bottom=bottom, swing=swing)

        # only work on the part of the picture the critter can reach
        x0, x1 = (PX - 6) * u, (PX + 24) * u
        y0, y1 = max(0, int((PT + min(top, top + 3 + min(g["lhy"], g["rhy"])) - 2) * u)), H * u
        h, w = y1 - y0, x1 - x0

        def pt(x: float, y: float) -> tuple[int, int]:  # cells -> 1/16 pixel
            return (round(((x + lean * (12 - y) + PX) * u - x0 + ox - .5) * 16),
                    round(((y + PT) * u - y0 + oy - .5) * 16))

        def block(dst, x: float, y: float, bw: float, bh: float, colour, r: float = 0.0) -> None:
            if bw <= 0.02 or bh <= 0.02:
                return
            if r:
                r = min(r, bw / 2, bh / 2)
                corners = ((x + bw - r, y + bh - r), (x + r, y + bh - r), (x + r, y + r), (x + bw - r, y + r))
                pts = [pt(cx + r * math.cos(a), cy + r * math.sin(a)) for q, (cx, cy) in enumerate(corners)
                       for a in (math.pi / 2 * (q + k / 4) for k in range(5))]
            else:
                pts = [pt(x, y), pt(x + bw, y), pt(x + bw, y + bh), pt(x, y + bh)]
            cv2.fillPoly(dst, [np.array(pts, np.int32)], colour, shift=4)

        body = np.zeros((h, w), np.uint8)
        for i, (dx, lift) in enumerate(feet):
            end = g[f"leg{i}"] - 0.95 * lift
            if end > bottom + 0.05:
                start = min(bottom - 1.2, end - 1)
                block(body, _LEG_X[i] + dx, start, 1, end - start, 255, .22)
        ay = top + 3
        for s, side, edge, sw in (("l", -1, left, -swing), ("r", 1, right, swing)):
            pts = [pt(edge - side * .7, ay + .7), pt(edge + side * g[s + "ex"], ay + g[s + "ey"] + .3 * sw),
                   pt(edge + side * g[s + "hx"], ay + g[s + "hy"] + .7 * sw)]
            for a, b in zip(pts, pts[1:]):
                cv2.line(body, a, b, 255, max(1, round(g[s + "th"] * u)), shift=4)
        block(body, left, top, right - left, bottom - top, 255, .6)

        # flat colours with a top-to-bottom light ramp, darker along the belly
        ys = (np.arange(h, dtype=np.float32) + y0 - oy) / u - PT
        ramp = (0.10 - 0.22 * np.clip((ys - top) / max(1, 12 - top), 0, 1))[:, None]
        rows = np.where(((ys >= bottom - 1) & (ys < bottom))[:, None], _SHADE, _BODY)
        rows = np.where(ramp > 0, rows + (255 - rows) * ramp, rows * (1 + ramp)).astype(np.uint8)
        fill = np.repeat(rows[:, None], w, 1)
        e = max(1, u // 2)

        def moved(dx: int, dy: int) -> np.ndarray:  # the silhouette, shifted
            out = np.zeros_like(body)
            out[max(dy, 0):h + min(dy, 0), max(dx, 0):w + min(dx, 0)] = \
                body[max(-dy, 0):h + min(-dy, 0), max(-dx, 0):w + min(-dx, 0)]
            return out

        # light catches edges facing up-left, shadow pools on edges facing down-right
        dark = cv2.bitwise_and(body, cv2.bitwise_not(cv2.bitwise_and(moved(-e, 0), moved(0, -e))))
        light = cv2.bitwise_and(body, cv2.bitwise_not(cv2.bitwise_and(moved(e, 0), moved(0, e))))
        light = cv2.bitwise_and(light, cv2.bitwise_not(dark))
        shade, shine = cv2.convertScaleAbs(fill, alpha=.72), cv2.convertScaleAbs(fill, alpha=.65, beta=89)
        cv2.copyTo(shade, dark, fill)
        cv2.copyTo(shine, light, fill)

        self._face(fill, g, block)

        ring = cv2.dilate(body, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * e + 1, 2 * e + 1)))
        part = np.zeros((h, w, 4), np.uint8)
        part[ring > 0] = (*_OUTLINE, 255)
        cv2.copyTo(cv2.merge([*cv2.split(fill), body]), body, part)
        img = np.zeros((H * u, W * u, 4), np.uint8)
        img[y0:y1, x0:x1] = part
        return img

    def _face(self, fill: np.ndarray, g: dict, block) -> None:
        top, left, right, look = g["top"], g["left"], g["right"], g["look"]
        ey = top + g["ey"]
        lx, rx = left + 2 + look, right - 3 + look
        k = min(1.0, g["cheek"])
        if k > 0.03:
            for x in (left + max(look, 0), right - 1 + min(look, 0)):
                block(fill, x + .5 - .5 * k, ey + 2.5 - .5 * k, k, k, _CHEEK.tolist(), .2)
        k = self.eye_open
        for s, x, side in (("eyel_", lx, 0), ("eyer_", rx, 1)):
            if self.eyes in _EYE_ART:
                for cx, cy in _EYE_ART[self.eyes][side]:
                    block(fill, x + cx, ey + 1 + (cy - 1) * k + .5 * (1 - k), 1, k, _EYE)
            else:
                bx, by, bw, bh = (g[s + p] for p in "xywh")
                block(fill, x + bx, ey + by + bh * (1 - k) / 2, bw, bh * k, _EYE)
                if self.eyes == "sparkle" and k > .9:
                    block(fill, x + bx + .1, ey + by + .1, .9, .9, _SHINE)
        k = min(1.0, g["cover"])
        if k > .03:  # paws sliding up over the eyes
            paw = (_SHADE * 1.04).tolist()
            for x in (lx - 1, rx):
                block(fill, x - .15, ey + (1 - k) * 4 - .15, 2.3, 2.3, _OUTLINE, .6)
                block(fill, x, ey + (1 - k) * 4, 2, 2, paw, .5)
        mx, my, k = (left + right) / 2 - 1 + look, top + g["my"], self.mouth_open
        if self.mouth:
            for cx, cy in _MOUTH_ART[self.mouth]:
                block(fill, mx + cx, my + cy * k + .5 * (1 - k), 1.02, k, _MOUTH)
            if self.mouth == "tongue":
                block(fill, mx + 1, my + 1, 1, k, _TONGUE)
        elif g["mh"] > .06:
            mh = min(g["mh"], 2.2) * k
            block(fill, mx, my + 1 - mh, g["mw"], mh, _MOUTH)

    def _props(self, img: np.ndarray, g: dict, u: int, ox: int, oy: int) -> None:
        top, left, right, lean = g["top"], g["left"], g["right"], g["lean"]
        ay, size, t = top + 3, max(0.0, self.prop_size), self.prop_t
        hx, hy = right - 1 + g["rax"], ay + g["ray"] + .7 * g["swing"]  # the cell the right hand is in

        def at(x: float, y: float) -> tuple[float, float]:  # cells -> pixels
            return (x + lean * (12 - y) + PX) * u + ox, (y + PT) * u + oy

        def put(name: str, x: float, y: float, scale: float = 1.0, angle: float = 0.0, grip=None,
                alpha: float = 1.0) -> None:
            """A piece with its middle at (x, y), or held at `grip` (a point inside it, in cells)."""
            pivot = ((grip[0] + 1) * u, (grip[1] + 1) * u) if grip else None
            self._paste(img, self._piece(name, u), *at(x, y), scale * size, angle, pivot, alpha)

        def string(points: list, colour: str = "S") -> None:
            line = np.array([[round(c * 16) for c in at(x, y)] for x, y in points], np.int32)
            cv2.polylines(img, [line], False, (*_bgr(sprites._PAL[colour]), 255), max(1, u // 4), cv2.LINE_8, 4)

        if self.prop == "yoyo":
            drop = 1.2 + 1.6 * (1 - math.cos(2 * math.pi * t))
            string([(hx + .5, hy + .5), (hx + .5, hy + drop)], "K")
            put("yoyo", hx + .5, hy + drop + 1, angle=t * 720)
        elif self.prop == "plane":
            k = t * 5
            put("plane", hx + 2.5 + 3 * k, hy + .5 - 2 * k, 1 - _smooth((k - 2) / 2), -20 * _smooth(k))
        elif self.prop == "bubbles":
            put("wand", hx + .5, hy - 1)
            for i in range(4):
                n = t * .45 + i / 4
                if n >= 1 or i == 0:  # the first ones appear one by one
                    age = n % 1.0
                    put("bubble", hx + 1 + (2, 6, 3, 8)[i] * age + .7 * math.sin(t * 2.5 + i * 2),
                        hy - 2.5 - 8 * age, _smooth(age * 5) * (.6 + .15 * i), alpha=1 - _smooth((age - .85) / .15))
        elif self.prop == "kite":
            kx, ky = hx + 5.5 + .9 * math.sin(t * 1.5), -4 + .7 * math.sin(t * 2.3)
            x, y = hx + .5, hy - .5
            string([(x + (kx - x) * q, y + (ky - y) * q + 1.6 * math.sin(math.pi * q)) for q in np.linspace(0, 1, 9)])
            put("kite", kx, ky, angle=9 * math.sin(t * 1.5 + .6), grip=(2.5, 2.5))
        elif self.prop == "watering":
            for i in range(3):
                age = (t * 1.8 + i / 3) % 1.0
                put("drop", hx + 6.8 + .7 * age, hy + 1 + (11 - hy) * age * age, .55 * _smooth(age * 6))
            grow, sway = min(4.0, .6 + t * .75), .25 * math.sin(t * 2)
            string([(hx + 7.5, 12), (hx + 7.5 + sway / 2, 12 - grow / 2), (hx + 7.5 + sway, 12 - grow)], "g")
            put("flower", hx + 7.5 + sway, 12 - grow, _smooth((grow - 2) / 1.5))
            put("can", hx + 2.5, hy + 1, angle=6 + 4 * math.sin(t * 3))
        elif self.prop == "bat":
            p = (t * 2.5) % 3  # wait for the ball, swing, follow through
            angle = -90 + 110 * _smooth((p - .75) / .35) - 110 * _smooth((p - 2.4) / .6)
            put("bat", hx + .5, hy + .5, angle=angle, grip=(1, 1))
            if p < 1:
                put("ball", hx + 13 - 8 * p, hy + 1.5 - 1.5 * math.sin(math.pi * p), .9 * _smooth(p * 5))
            elif p < 2.4:
                put("ball", hx + 5 + 7 * (p - 1), hy + 1.5 - 11 * (p - 1), .9 * (1 - _smooth((p - 1.7) / .6)))
        else:
            now, hang = self._prop_picture(self.art_now, u)
            if now is None:
                return
            if self.art_old and self.art_fade < 1:  # one drawing melts into the next
                old = self._prop_picture((*self.art_old[:2], *self.art_now[2:]), u)[0]
                x0, y0 = min(now[1], old[1]), min(now[2], old[2])
                x1 = max(p[1] + p[0].shape[1] for p in (now, old))
                y1 = max(p[2] + p[0].shape[0] for p in (now, old))
                mix = np.zeros((y1 - y0, x1 - x0, 4), np.float32)
                for (pic, a, b), k in ((now, self.art_fade), (old, 1 - self.art_fade)):
                    mix[b - y0:b - y0 + pic.shape[0], a - x0:a - x0 + pic.shape[1]] += pic * np.float32(k)
                now = np.rint(mix).astype(np.uint8), x0, y0
            middle = (left + right) / 2
            x, y = {"head": (middle, top), "face": (middle + g["look"], top + g["ey"]), "chest": (middle, ay),
                    "lhand": (left + g["lax"], ay + g["lay"]), "hand": (hx, hy)}[_anchor(self.prop)]
            pic, a, b = now
            self._paste(img, pic, *at(x, y), size, 0.0, ((hang[0] + PX) * u - a, (hang[1] + PT) * u - b))
            if self.prop == "headphones":  # music notes floating off
                for i in range(2):
                    age = (t * .7 + i / 2) % 1.0
                    side = right + 2.5 + 1.5 * age if i else left - 2.5 - 1.5 * age
                    put("note", side + .6 * math.sin(t * 3 + i * 3), top - .5 - 5 * age,
                        .75 * _smooth(age * 5), 10 * math.sin(t * 4 + i), alpha=1 - _smooth((age - .7) / .3))
