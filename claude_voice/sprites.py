"""Pixel-art mascot: a small orange Claude-style critter, drawn on an 18 x 14 grid.

build_frame() returns rows of colours (None = transparent) for one pose. Poses are
combined from parts (body shape, eyes, gaze, mouth, arms, legs), so every expression
works with every movement.
"""

from __future__ import annotations

# The body is drawn on an 18 x 14 grid; the canvas has room around it for props.
PX, PT = 10, 9  # free columns on each side, free rows on top
W, H = 18 + 2 * PX, 14 + PT
FEET = 12 + PT  # first row below the feet; the mascot "stands" on this line

BODY = "#D97757"
SHADE = "#B4583A"
EYE = "#1E1B18"
MOUTH = "#5A2416"
CHEEK = "#E9967A"
SHINE = "#FFFFFF"
TONGUE = "#E85C6A"

_BODIES = {  # top, bottom, left, right
    "normal": (3, 9, 4, 13),
    "tall": (2, 9, 5, 12),  # stretched (jumping up)
    "squash": (4, 9, 3, 14),  # squashed (landing)
    "flat": (7, 11, 2, 15),  # lying down
}
_LEGS = {
    "stand": {5: (10, 11), 7: (10, 11), 10: (10, 11), 12: (10, 11)},
    "walk1": {5: (10, 11), 7: (10,), 10: (10, 11), 12: (10,)},
    "walk2": {5: (10,), 7: (10, 11), 10: (10,), 12: (10, 11)},
    "jump": {5: (10,), 7: (10,), 10: (10,), 12: (10,)},
    "dangle": {5: (10, 11, 12), 7: (10, 11), 10: (10, 11), 12: (10, 11, 12)},
    "tap": {5: (10, 11), 7: (10, 11), 10: (10, 11), 12: (10,)},
    "sit": {},
    "none": {},
    # sitting on an edge, legs hanging over it and swinging
    "hang1": {5: (12, 13), 7: (12,), 10: (12, 13), 12: (12,)},
    "hang2": {5: (12,), 7: (12, 13), 10: (12,), 12: (12, 13)},
}
# Arm pose per side: (left, right)
_ARMS = {
    "out": ("mid", "mid"), "up": ("up", "up"), "down": ("low", "low"),
    "wave": ("mid", "up"), "wave2": ("mid", "high"), "swing1": ("low", "mid"),
    "swing2": ("mid", "low"), "shrug": ("high", "high"), "point": ("mid", "far"),
    "hips": ("hip", "hip"), "cover": ("cover", "cover"), "flail1": ("up", "low"), "flail2": ("low", "up"),
}


def _arm(kind: str, side: int, edge: int, ay: int) -> list[tuple[int, int]]:
    """Cells of one arm. side -1 = left (edge = body's left x), +1 = right."""
    a, b = edge + side, edge + 2 * side  # next to the body, one further out
    return {
        "mid": [(b, ay), (a, ay), (b, ay + 1), (a, ay + 1)],
        "up": [(a, ay - 2), (b, ay - 3), (a, ay - 3), (b, ay - 4)],
        "high": [(a, ay - 1), (b, ay - 1), (b, ay - 2)],
        "low": [(a, ay + 1), (a, ay + 2)],
        "far": [(a, ay), (b, ay), (b + side, ay), (a, ay + 1)],
        "hip": [(a, ay), (b, ay + 1), (a, ay + 2)],
        "cover": [(a, ay - 1)],  # the hands themselves are drawn over the eyes
    }[kind]


def build_frame(
    eyes: str = "open",  # open, wide, closed, half, happy, up
    look: int = 0,  # -1 left, 0 ahead, 1 right
    mouth: str = "",  # "", small, open, smile
    arms: str = "out",  # see _ARMS
    legs: str = "stand",  # see _LEGS
    bob: int = 0,  # push the body down (breathing, steps)
    body: str = "normal",  # normal, tall, squash
    look_y: int = 0,  # -1 up, 0 ahead, 1 down
    blush: bool = False,
    prop: str = "",  # an item it's using, see PROPS
    pframe: int = 0,  # the prop's animation frame
) -> list[list[str | None]]:
    grid: list[list[str | None]] = [[None] * W for _ in range(H)]
    top, bottom, left, right = _BODIES[body]
    dy = (2 if legs in ("sit", "hang1", "hang2") else 0) + bob
    if eyes == "up":
        eyes, look_y = "open", -1

    def px(x: int, y: int, colour: str, moves: bool = True) -> None:
        x, y = x + PX, (y + dy if moves else y) + PT
        if 0 <= x < W and 0 <= y < H:
            grid[y][x] = colour

    for x, rows in _LEGS.get(legs, {}).items():  # legs first: a squashed body overlaps them
        for y in rows:
            px(x, y, BODY, moves=False)

    for y in range(top, bottom + 1):
        for x in range(left, right + 1):
            px(x, y, SHADE if y == bottom else BODY)

    ay = top + 3
    lk, rk = _ARMS.get(arms, _ARMS["out"])
    for x, y in _arm(lk, -1, left, ay) + _arm(rk, 1, right, ay):
        px(x, y, BODY)

    ey = min(max(top + 2 + look_y, top + 1), bottom - 2)
    lx, rx = left + 2 + look, right - 2 + look
    eye_cells = {
        "open": [(lx, ey), (lx, ey + 1), (rx, ey), (rx, ey + 1)],
        "wide": [(lx - 1, ey), (lx, ey), (lx - 1, ey + 1), (lx, ey + 1),
                 (rx, ey), (rx + 1, ey), (rx, ey + 1), (rx + 1, ey + 1)],
        "closed": [(lx - 1, ey + 1), (lx, ey + 1), (rx, ey + 1), (rx + 1, ey + 1)],
        "half": [(lx, ey + 1), (rx, ey + 1)],
        "happy": [(lx - 1, ey + 1), (lx, ey), (lx + 1, ey + 1), (rx - 1, ey + 1), (rx, ey), (rx + 1, ey + 1)],
        # droopy outer corners and worried brows
        "sad": [(lx, ey), (lx, ey + 1), (lx - 1, ey + 1), (rx, ey), (rx, ey + 1), (rx + 1, ey + 1),
                (lx + 1, ey - 1), (rx - 1, ey - 1)],
        # brows slanting down into the eyes
        "angry": [(lx - 1, ey - 1), (lx, ey), (lx, ey + 1), (rx + 1, ey - 1), (rx, ey), (rx, ey + 1)],
        "wink": [(lx, ey), (lx, ey + 1), (rx, ey + 1), (rx + 1, ey + 1)],
        "x": [(lx - 1, ey), (lx + 1, ey), (lx, ey + 1), (lx - 1, ey + 2), (lx + 1, ey + 2),
              (rx - 1, ey), (rx + 1, ey), (rx, ey + 1), (rx - 1, ey + 2), (rx + 1, ey + 2)],
        "squint": [(lx - 1, ey + 1), (lx, ey + 1), (rx, ey + 1), (rx + 1, ey + 1)],
        "skeptic": [(lx - 1, ey), (lx, ey), (lx - 1, ey + 1), (lx, ey + 1), (rx, ey + 1), (rx + 1, ey + 1)],
        "laugh": [(lx - 1, ey - 1), (lx, ey), (lx - 1, ey + 1), (rx + 1, ey - 1), (rx, ey), (rx + 1, ey + 1)],
        "sparkle": [(lx - 1, ey), (lx, ey), (lx - 1, ey + 1), (lx, ey + 1),
                    (rx, ey), (rx + 1, ey), (rx, ey + 1), (rx + 1, ey + 1)],
    }[eyes]
    for x, y in eye_cells:
        px(x, y, EYE)
    if eyes == "sparkle":
        px(lx - 1, ey, SHINE)
        px(rx, ey, SHINE)
    if arms == "cover":  # paws over the eyes
        for x in (lx - 1, lx, rx, rx + 1):
            for y in (ey, ey + 1):
                px(x, y, SHADE)
    if blush and eyes != "happy":
        px(left + max(look, 0), ey + 2, CHEEK)
        px(right + min(look, 0), ey + 2, CHEEK)
    if eyes == "happy":
        px(left + max(look, 0), ey + 2, CHEEK)
        px(right + min(look, 0), ey + 2, CHEEK)

    my = min(ey + 3, bottom)
    mx = (left + right) // 2 + look
    if mouth == "small":
        px(mx, my, MOUTH)
        px(mx + 1, my, MOUTH)
    elif mouth == "open":
        for x in (mx, mx + 1):
            px(x, my - 1, MOUTH)
            px(x, my, MOUTH)
    elif mouth == "smile":
        for x, y in ((mx - 1, my - 1), (mx, my), (mx + 1, my), (mx + 2, my - 1)):
            px(x, y, MOUTH)
    elif mouth == "frown":
        for x, y in ((mx - 1, my), (mx, my - 1), (mx + 1, my - 1), (mx + 2, my)):
            px(x, y, MOUTH)
    elif mouth == "grin":
        for x in range(mx - 1, mx + 3):
            px(x, my - 1, MOUTH)
        px(mx, my, MOUTH)
        px(mx + 1, my, MOUTH)
    elif mouth == "tongue":
        for x, y in ((mx - 1, my - 1), (mx, my), (mx + 1, my), (mx + 2, my - 1)):
            px(x, y, MOUTH)
        px(mx + 1, my + 1, TONGUE)
    elif mouth == "wobble":
        for x, y in ((mx - 1, my), (mx, my - 1), (mx + 1, my), (mx + 2, my - 1)):
            px(x, y, MOUTH)
    if prop:
        _draw_prop(px, prop, pframe, top, bottom, left, right, ay, ey, lx, rx, lk, rk)
    return grid


# -- props: original pixel-art items it pulls out and plays with ---------------------------
_PAL = {
    "K": "#1E1B18", "W": "#FFFFFF", "L": "#C9CED6", "S": "#7A818C", "D": "#3A3F47", "R": "#E0464E",
    "Y": "#F2C84B", "B": "#4A90E2", "C": "#8FD3F4", "G": "#4CAF50", "g": "#2E7D32", "N": "#8B5A2B",
    "n": "#C68B59", "P": "#F48FB1", "M": "#9C6ADE", "O": "#F39C34", "T": "#F5E6C8", "w": "#E8EEF5",
}
# name: (anchor, dx, dy, frames). The art's top-left goes at anchor + (dx, dy).
# Anchors: hand = the right hand (follows the arm), lhand = left hand, head = above the middle
# of the head, chest = middle of the body.
PROPS: dict[str, tuple[str, int, int, list[list[str]]]] = {
    "chai": ("hand", 0, -3, [  # a clay cup of chai, steaming
        [".L.L", "L.L.", "nnnn", "NnnN", ".NN."],
        ["L.L.", ".L.L", "nnnn", "NnnN", ".NN."]]),
    "popcorn": ("lhand", -4, -2, [
        [".....", ".Y.Y.", "YWYWY", "RWRWR", "RWRWR", ".RWR."],
        ["..Y..", "Y.Y..", "YWYWY", "RWRWR", "RWRWR", ".RWR."]]),
    "book": ("chest", -3, 1, [
        ["BWWKWWB", "BWLKLWB", "BWWKWWB", "BBBBBBB"],
        ["BWWKWWB", "BWWKLWB", "BWLKWWB", "BBBBBBB"]]),
    "umbrella": ("hand", -3, -6, [
        ["..RRR..", ".RRRRR.", "RWRWRWR", "...N...", "...N...", "...N...", "..NN..."],
        ["..WWW..", ".WRWRW.", "WRWRWRW", "...N...", "...N...", "...N...", "..NN..."]]),
    "balloon": ("hand", -2, -9, [
        [".RR.", "RWRR", "RRRR", "RRRR", ".RR.", "..R.", "..K.", ".K..", "..K.", "..K."],
        [".RR.", "RWRR", "RRRR", "RRRR", ".RR.", "..R.", ".K..", "..K.", ".K..", "..K."]]),
    "icecream": ("hand", -1, -5, [
        [".PP.", "PPWP", "PPPP", "nNnN", ".nN.", ".Nn.", "..n."],
        ["....", ".PP.", "PPPP", "nNnN", ".nN.", ".Nn.", "..n."]]),
    "magnifier": ("hand", -4, -4, [
        [".SS..", "SCCS.", "SCWS.", ".SSN.", "...NN"],
        [".SS..", "SWCS.", "SCCS.", ".SSN.", "...NN"]]),
    "guitar": ("chest", -4, -2, [
        ["......KK", ".....N..", "....N...", ".OON....", "OOKOO...", "OOOOO...", ".OOO...."],
        ["......KK", ".....N..", "....N.Y.", ".OON....", "OOKOO..Y", "OOOOO...", ".OOO...."]]),
    "camera": ("chest", -2, -3, [
        [".DD..", "DDDDD", "DCWCD", "DDDDD"],
        ["W.W.W", ".DD..", "DDDDD", "DWWWD", "DDDDD", "W.W.W"]]),
    "bulb": ("head", -2, -7, [
        [".YYY.", "YWYYY", "YYYYY", ".YYY.", "..S..", ".SSS."],
        ["Y.Y.Y", ".YYY.", "YWYYY", "YYYYY", ".YYY.", ".SSS."]]),
    "poof": ("hand", -2, -2, [
        ["..W..", ".W.W.", "W.Y.W", ".W.W.", "..W.."],
        ["W...W", "..Y..", ".YWY.", "..Y..", "W...W"]]),
    "question": ("head", -1, -6, [
        [".YY.", "Y..Y", "..Y.", "....", "..Y."],
        [".YY.", "Y..Y", "..Y.", "....", "..Y."]]),
    "dots": ("head", -3, -3, [
        ["W......"], ["W..W..."], ["W..W..W"]]),
    "spark": ("head", -3, -6, [
        ["...Y...", ".Y.Y.Y.", "..Y.Y..", "......."],
        ["Y..Y..Y", ".Y...Y.", ".......", "Y.....Y"]]),
    "partyhat": ("head", -2, -5, [
        ["..Y..", "..M..", ".MYM.", ".YMY.", "MYMYM"],
        ["..W..", "..M..", ".MYM.", ".YMY.", "MYMYM"]]),
}


def _hand(kind: str, side: int, edge: int, ay: int) -> tuple[int, int]:
    """Where the hand at the end of an arm is."""
    a, b = edge + side, edge + 2 * side
    return {"mid": (b, ay), "up": (b, ay - 4), "high": (b, ay - 2), "low": (a, ay + 2),
            "far": (b + side, ay), "hip": (b, ay + 1), "cover": (a, ay - 1)}.get(kind, (b, ay))


def _art(px, art: list[str], x0: int, y0: int) -> None:
    for j, row in enumerate(art):
        for i, ch in enumerate(row):
            if ch != ".":
                px(x0 + i, y0 + j, _PAL[ch])


def _draw_prop(px, prop, f, top, bottom, left, right, ay, ey, lx, rx, lk, rk) -> None:
    cx = (left + right) // 2
    if prop in PROPS:
        anchor, dx, dy, frames = PROPS[prop]
        ax, ay2 = {"hand": _hand(rk, 1, right, ay), "lhand": _hand(lk, -1, left, ay),
                   "head": (cx, top), "chest": (cx, ay)}[anchor]
        _art(px, frames[f % len(frames)], ax + dx, ay2 + dy)
        return
    if prop == "headphones":
        for x in range(left, right + 1):
            px(x, top - 1, "#3A3F47")
        for x, y in ((left - 1, top), (right + 1, top), (left - 1, top + 1), (right + 1, top + 1)):
            px(x, y, "#3A3F47")
        for y in (ey, ey + 1):
            px(left - 1, y, "#E0464E")
            px(right + 1, y, "#E0464E")
        if f % 2:  # music notes floating off
            px(right + 3, top - 3, "#1E1B18")
            px(right + 3, top - 2, "#1E1B18")
            px(right + 2, top - 1, "#1E1B18")
    elif prop == "sunglasses":
        for x0 in (lx - 1, rx - 1):
            for x in range(x0, x0 + 3):
                px(x, ey, "#1E1B18")
                px(x, ey + 1, "#1E1B18")
            px(x0, ey, "#FFFFFF")
        for x in range(lx + 2, rx - 1):
            px(x, ey, "#1E1B18")
    elif prop == "nightcap":
        _art(px, ["........BW", "......BB..", "...BBBBB..", ".BBBBBBBB.", "WWWWWWWWWW"], left, top - 4)
    elif prop == "spyglass":  # held to the right eye, pointing out
        _art(px, ["NYYYYC", "NYYYYC"], rx, ey)
    elif prop == "bat":  # cricket: ready, swing, ball flies off
        hx, hy = _hand(rk, 1, right, ay)
        if f % 3 == 0:
            _art(px, ["TT", "TT", "TT", "TT", "TT", "KK", "KK"], hx, hy - 6)
        else:
            _art(px, ["KKTTTTT", "KKTTTTT"], hx, hy)
            if f % 3 == 2:
                px(hx + 9, hy - 3, "#E0464E")
                px(hx + 10, hy - 3, "#E0464E")
        if f % 3 == 0:
            px(hx + 7, hy + 1, "#E0464E")  # the ball coming in
    elif prop == "yoyo":
        hx, hy = _hand(rk, 1, right, ay)
        n = (1, 2, 4, 2)[f % 4]
        for k in range(1, n):
            px(hx, hy + k, "#1E1B18")
        _art(px, ["RR", "RR"], hx, hy + n)
    elif prop == "bubbles":  # blowing bubbles with a little wand
        hx, hy = _hand(rk, 1, right, ay)
        px(hx, hy - 1, "#7A818C")
        px(hx, hy - 2, "#8FD3F4")
        ring = [".C.", "C.C", ".C."]
        for k, (bx, by) in enumerate(((2, -4), (4, -7), (1, -9))):
            if k <= f % 4:
                _art(px, ring, hx + bx + (f + k) % 2, hy + by - (f % 4))
    elif prop == "plane":  # a paper plane, thrown and flying off
        hx, hy = _hand(rk, 1, right, ay)
        _art(px, ["L....", ".LWWW", "L...."], hx + 3 * (f % 4), hy - 1 - 2 * (f % 4))
    elif prop == "kite":
        hx, hy = _hand(rk, 1, right, ay)
        kx, ky = hx + 5 + f % 2, top - 8 + (f // 2) % 2
        for k in range(1, 6):  # the string
            px(hx + k * (kx - hx) // 6, hy - 1 - k * (hy - ky - 3) // 6, "#7A818C")
        _art(px, ["..R..", ".RYR.", "RYGYR", ".RYR.", "..R..", "..M..", ".M...", "..M.."], kx - 2, ky - 2)
    elif prop == "watering":  # watering a little plant that grows
        hx, hy = _hand(rk, 1, right, ay)
        _art(px, [".SSS...", "SSSSS.S", "SSSSSS.", ".SSS..."], hx - 1, hy - 1)
        if f % 2:
            px(hx + 6, hy + 2, "#8FD3F4")
            px(hx + 7, hy + 4, "#8FD3F4")
        grow = min(f // 2, 3)
        base = 11  # the row the feet stand on (ground)
        for k in range(grow + 1):
            px(hx + 7, base - k, "#2E7D32", moves=False)
        if grow >= 2:
            px(hx + 6, base - grow, "#E0464E", moves=False)
            px(hx + 8, base - grow, "#E0464E", moves=False)
            px(hx + 7, base - grow - 1, "#F2C84B", moves=False)
