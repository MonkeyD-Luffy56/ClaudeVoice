"""Cut the mascot's poses out of assets/mascot/sheet.png (7 x 4 grid) into transparent PNGs.

Run: .venv/Scripts/python.exe tools/make_stickers.py
"""
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "mascot"
NAMES = [
    ["normal", "happy", "excited", "sad", "crying", "angry", "annoyed"],
    ["confused", "surprised", "shocked", "sleepy", "sleeping", "tired", "bored"],
    ["thinking", "pouting", "shy", "embarrassed", "hurt", "scared", "determined"],
    ["waving", "pointing", "running", "jumping", "falling", "dizzy", "ko"],
]
ROWS = [(4, 258), (290, 500), (545, 740), (778, 972)]


def cut(cell: np.ndarray, pad: int) -> np.ndarray:
    hsv = cv2.cvtColor(cell, cv2.COLOR_BGR2HSV).astype(int)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    orange = (h >= 8) & (h <= 28) & (s > 140) & (v > 170)
    white = (s < 32) & (v > 226)
    teal = (h >= 80) & (h <= 100) & (s > 90) & (v > 120)
    navy = (h >= 100) & (h <= 130) & (s > 110) & (v < 175)
    red = ((h <= 6) | (h >= 170)) & (s > 100) & (v > 120)
    fg = (orange | white | teal | navy | red).astype(np.uint8) * 255
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    # fill holes
    flood = fg.copy()
    mask = np.zeros((fg.shape[0] + 2, fg.shape[1] + 2), np.uint8)
    cv2.floodFill(flood, mask, (0, 0), 255)
    fg = fg | cv2.bitwise_not(flood)
    n, lab, stats, cent = cv2.connectedComponentsWithStats(fg)
    H, W = fg.shape
    keep = np.zeros_like(fg)
    if n > 1:
        # the body: the biggest piece whose centre is inside this pose's own cell (not a neighbour's)
        inner = [i for i in range(1, n) if pad < cent[i][0] < W - pad]
        big = max(inner, key=lambda i: stats[i, cv2.CC_STAT_AREA])
        bx, by, bw, bh = stats[big, :4]
        for i in range(1, n):
            x, y, w, h, area = stats[i]
            touches = x <= 1 or y <= 1 or x + w >= W - 1 or y + h >= H - 1
            near = x < bx + bw + 40 and x + w > bx - 40 and y < by + bh + 10 and y + h > by - 60
            own = pad < cent[i][0] < W - pad
            if i == big or (area > 0.01 * stats[big, 4] and near and own and not touches):
                keep[lab == i] = 255
    fg = keep
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    rgba = cv2.cvtColor(cell, cv2.COLOR_BGR2BGRA)
    rgba[..., 3] = fg
    ys, xs = np.nonzero(fg)
    return rgba[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def main() -> None:
    sheet = cv2.imread(str(OUT / "sheet.png"))
    W = sheet.shape[1]
    for r, (y0, y1) in enumerate(ROWS):
        for c, name in enumerate(NAMES[r]):
            pad = 40  # look a little into the neighbours' cells, for poses that stick out
            x0, x1 = round(c * W / 7) - pad, round((c + 1) * W / 7) + pad
            cell = cv2.copyMakeBorder(sheet, 0, 0, pad, pad, cv2.BORDER_REPLICATE)[y0:y1, x0 + pad:x1 + pad]
            cv2.imwrite(str(OUT / f"{name}.png"), cut(cell, pad + 20))
    print("done")


if __name__ == "__main__":
    main()
