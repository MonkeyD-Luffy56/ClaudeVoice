"""Writes assets/claude_voice.ico from the mascot sprite (PNG-in-ICO, several sizes)."""

import struct
from pathlib import Path

import cv2
import numpy as np

from claude_voice.sprites import H, W, build_frame


def render(size: int) -> bytes:
    grid = build_frame(eyes="happy", arms="wave")
    side = max(W, H)
    img = np.zeros((side, side, 4), np.uint8)
    oy = (side - H) // 2 + 1
    for y, row in enumerate(grid):
        for x, c in enumerate(row):
            if c and 0 <= y + oy < side:
                img[y + oy, x] = (int(c[5:7], 16), int(c[3:5], 16), int(c[1:3], 16), 255)
    img = cv2.resize(img, (size, size), interpolation=cv2.INTER_NEAREST)
    ok, png = cv2.imencode(".png", img)
    return png.tobytes()


sizes = [16, 24, 32, 48, 64, 128, 256]
pngs = [render(s) for s in sizes]
header = struct.pack("<HHH", 0, 1, len(sizes))
offset = 6 + 16 * len(sizes)
entries, data = b"", b""
for s, png in zip(sizes, pngs):
    entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(png), offset + len(data))
    data += png
out = Path(__file__).parent / "assets" / "claude_voice.ico"
out.parent.mkdir(exist_ok=True)
out.write_bytes(header + entries + data)
print("wrote", out)


# Phone app icons (opaque dark tile: iOS doesn't allow transparent home-screen icons)
def tile(size: int) -> np.ndarray:
    grid = build_frame(eyes="happy", arms="wave", mouth="smile")
    px = int(size * 0.62 / W)
    img = np.zeros((size, size, 3), np.uint8)
    img[:] = (0x0D, 0x10, 0x14)
    ox, oy = (size - W * px) // 2, (size - H * px) // 2 + px
    for y, row in enumerate(grid):
        for x, c in enumerate(row):
            if c:
                img[oy + y * px: oy + (y + 1) * px, ox + x * px: ox + (x + 1) * px] = (int(c[5:7], 16), int(c[3:5], 16), int(c[1:3], 16))
    return img


mobile = Path(__file__).parent / "claude_voice" / "mobile"
for name, size in (("icon-192.png", 192), ("icon-512.png", 512), ("apple-touch-icon.png", 180)):
    cv2.imwrite(str(mobile / name), tile(size))
print("wrote phone icons")
