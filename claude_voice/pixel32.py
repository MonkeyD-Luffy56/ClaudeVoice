"""A 32-bit-era look for the pixel critter: the same grid, rendered finer and richer.

The 8-bit grid from sprites.build_frame is doubled with Scale2x (rounds off stair-step diagonals the
way the classic upscaler does), then given a top-to-bottom light ramp, a highlight rim where light
comes from the top-left, a shadow rim on the bottom-right, and a dark outline round the silhouette.
Every pose, expression and prop gets the look automatically.
"""

from __future__ import annotations

import numpy as np
from PIL import Image


def _rgb(c: str) -> tuple[int, int, int]:
    return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)


def _scale2x(lab: np.ndarray) -> np.ndarray:
    """Scale2x (EPX) on a label image: each cell becomes 2x2, corners follow matching neighbours."""
    p = np.pad(lab, 1, mode="edge")
    c = p[1:-1, 1:-1]
    a, b = p[:-2, 1:-1], p[1:-1, 2:]  # up, right
    d, cc = p[2:, 1:-1], p[1:-1, :-2]  # down, left
    e0 = np.where((cc == a) & (cc != d) & (a != b), a, c)  # top-left
    e1 = np.where((a == b) & (a != cc) & (b != d), b, c)  # top-right
    e2 = np.where((d == cc) & (d != b) & (cc != a), cc, c)  # bottom-left
    e3 = np.where((b == d) & (b != a) & (d != cc), d, c)  # bottom-right
    out = np.empty((lab.shape[0] * 2, lab.shape[1] * 2), lab.dtype)
    out[0::2, 0::2], out[0::2, 1::2], out[1::2, 0::2], out[1::2, 1::2] = e0, e1, e2, e3
    return out


def render(grid: list[list[str | None]], scale: int, key: str) -> Image.Image:
    """The frame at `scale` screen pixels per grid cell, 32-bit style, on the key colour."""
    colours = sorted({c for row in grid for c in row if c})
    index = {c: i + 1 for i, c in enumerate(colours)}  # 0 = transparent
    lab = np.array([[index.get(c, 0) if c else 0 for c in row] for row in grid], np.int16)
    pal = np.zeros((len(colours) + 1, 3), np.float32)
    for c, i in index.items():
        pal[i] = _rgb(c)
    dark = (pal @ np.float32([0.3, 0.59, 0.11])) <= 70
    dark[0] = False
    plain = lab.repeat(2, 0).repeat(2, 1)
    lab = _scale2x(lab)
    keep = dark[plain] | dark[lab]  # eyes, mouth and small dark details stay crisp squares
    lab = np.where(keep, plain, lab)
    rgb = pal[lab]
    solid = lab > 0
    luma = rgb @ np.float32([0.3, 0.59, 0.11])
    shadeable = solid & (luma > 70)  # leave eyes, mouth and dark details crisp

    # light ramp over the figure: a touch brighter on top, deeper at the base
    ys = np.nonzero(solid.any(1))[0]
    if len(ys):
        t = (np.arange(lab.shape[0], dtype=np.float32) - ys.min()) / max(1, ys.max() - ys.min())
        ramp = (0.10 - 0.22 * t)[:, None, None]  # +10% .. -12%
        lit = np.where(ramp > 0, rgb + (255 - rgb) * ramp, rgb * (1 + ramp))
        rgb = np.where(shadeable[..., None], lit, rgb)

    def shifted(m: np.ndarray, dy: int, dx: int) -> np.ndarray:
        out = np.zeros_like(m)
        h, w = m.shape
        out[max(dy, 0):h + min(dy, 0), max(dx, 0):w + min(dx, 0)] = \
            m[max(-dy, 0):h + min(-dy, 0), max(-dx, 0):w + min(-dx, 0)]
        return out

    # rims: light catches edges facing up-left, shadow pools on edges facing down-right
    open_ul = ~shifted(solid, 1, 0) | ~shifted(solid, 0, 1)  # nothing above, or nothing to the left
    open_dr = ~shifted(solid, -1, 0) | ~shifted(solid, 0, -1)  # nothing below, or to the right
    near_dr = open_dr | ~shifted(solid, -2, 0) | ~shifted(solid, 0, -2)
    hi = shadeable & open_ul & ~open_dr
    lo = shadeable & near_dr & ~hi
    rgb = np.where(hi[..., None], rgb + (255 - rgb) * 0.35, rgb)
    rgb = np.where(lo[..., None], rgb * 0.72, rgb)

    # dark outline one sub-pixel wide around the whole silhouette
    ring = ~solid & (shifted(solid, 1, 0) | shifted(solid, -1, 0) | shifted(solid, 0, 1) | shifted(solid, 0, -1))
    outline = np.float32(_rgb("#3B1C12"))
    out = np.empty(rgb.shape, np.float32)
    out[:] = _rgb(key)
    out[solid] = rgb[solid]
    out[ring] = outline

    img = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")
    w, h = len(grid[0]) * scale, len(grid) * scale
    return img.resize((w, h), Image.NEAREST)  # each sub-pixel = scale/2 screen pixels


def render64(grid: list[list[str | None]], scale: int, key: str) -> Image.Image:
    """64-bit era: the same critter as a smooth, softly lit 3D-looking toy. Curves are smoothed by two
    Scale2x passes, then each part is shaded like a rounded surface (diffuse light from the top-left,
    a soft specular highlight, darker towards its rim) with a thin dark outline."""
    import cv2

    colours = sorted({c for row in grid for c in row if c})
    index = {c: i + 1 for i, c in enumerate(colours)}
    lab = np.array([[index.get(c, 0) if c else 0 for c in row] for row in grid], np.int16)
    pal = np.zeros((len(colours) + 1, 3), np.float32)
    for c, i in index.items():
        pal[i] = _rgb(c)
    dark = (pal @ np.float32([0.3, 0.59, 0.11])) <= 70
    dark[0] = False
    plain = lab.repeat(4, 0).repeat(4, 1)
    smooth = _scale2x(_scale2x(lab))
    lab4 = np.where(dark[plain] | dark[smooth], plain, smooth)
    h, w = len(grid) * scale, len(grid[0]) * scale
    lab = cv2.resize(lab4.astype(np.uint16), (w, h), interpolation=cv2.INTER_NEAREST).astype(np.int16)
    rgb = pal[lab]
    solid = lab > 0
    luma = rgb @ np.float32([0.3, 0.59, 0.11])
    shadeable = solid & (luma > 70)

    # a dome over the body: height grows with the distance from the silhouette's edge
    body = solid.astype(np.uint8)  # the whole silhouette, eyes included, so the face stays smooth
    dist = cv2.distanceTransform(body, cv2.DIST_L2, 5)
    r = max(2.0, float(dist.max()))
    height = np.sqrt(np.clip(dist / r, 0, 1)) * r
    height = cv2.GaussianBlur(height, (0, 0), max(1.5, scale * 1.2))
    gy, gx = np.gradient(height)
    n = np.dstack([-gx, -gy, np.ones_like(gx) * 0.9])
    n /= np.linalg.norm(n, axis=2, keepdims=True)
    light = np.float32([-0.45, -0.6, 0.66])
    light /= np.linalg.norm(light)
    diffuse = np.clip(n @ light, 0, 1)
    half = light + np.float32([0, 0, 1])
    half /= np.linalg.norm(half)
    spec = np.clip(n @ half, 0, 1) ** 28
    shade = 0.55 + 0.6 * diffuse  # ambient + diffuse
    lit = rgb * shade[..., None] + 255 * 0.45 * spec[..., None]
    rgb = np.where(shadeable[..., None], lit, rgb)

    ring = ~solid & (cv2.dilate(solid.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0)
    out = np.empty(rgb.shape, np.float32)
    out[:] = _rgb(key)
    out[solid] = rgb[solid]
    out[ring] = _rgb("#3B1C12")
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")
