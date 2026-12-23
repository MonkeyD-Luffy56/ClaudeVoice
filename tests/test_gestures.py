"""Gesture control: both hands, the extra pinches, palm swipe = Alt+Tab, thumbs, dial, counting, slider, wave.
Fake mouse and keyboard: nothing real is clicked or pressed."""
import math
from claude_voice import gestures as G
from pynput.keyboard import Key
from pynput.mouse import Button

# hand points MediaPipe found in four sample photos (mirrored, as the app sees them)
REAL = {"fist": {"aspect": 1.0113, "hands": [[[0.4958, 0.6517, -0.0], [0.3861, 0.5642, -0.068], [0.296, 0.4483, -0.1177], [0.3071, 0.3365, -0.1673], [0.4091, 0.3086, -0.2002], [0.3989, 0.2953, -0.0433], [0.3816, 0.2109, -0.1287], [0.3696, 0.3348, -0.1634], [0.3908, 0.3661, -0.1783], [0.4863, 0.3149, -0.0438], [0.4664, 0.2482, -0.1336], [0.4511, 0.3876, -0.1369], [0.468, 0.3965, -0.1219], [0.573, 0.3427, -0.0599], [0.5519, 0.2718, -0.146], [0.5258, 0.4036, -0.1103], [0.5412, 0.419, -0.0664], [0.6581, 0.3819, -0.0829], [0.6273, 0.3129, -0.1201], [0.6002, 0.4003, -0.0887], [0.6127, 0.424, -0.0555]]]}, "pointing_up": {"aspect": 0.9521, "hands": [[[0.5242, 0.7482, -0.0], [0.4624, 0.6643, -0.0602], [0.4223, 0.5642, -0.1088], [0.4702, 0.5039, -0.1575], [0.5572, 0.4907, -0.2], [0.5318, 0.4423, -0.0512], [0.526, 0.3241, -0.1167], [0.514, 0.2532, -0.1519], [0.5179, 0.1891, -0.1754], [0.606, 0.4782, -0.0533], [0.5843, 0.4271, -0.1288], [0.5444, 0.5239, -0.1357], [0.5628, 0.5652, -0.1266], [0.6687, 0.5262, -0.0668], [0.6422, 0.4878, -0.1379], [0.591, 0.5683, -0.1111], [0.6076, 0.5958, -0.0782], [0.7226, 0.5829, -0.0871], [0.7006, 0.536, -0.1248], [0.651, 0.588, -0.1022], [0.6567, 0.6123, -0.0775]]]}, "thumb_up": {"aspect": 0.9409, "hands": [[[0.353, 0.6624, -0.0], [0.3596, 0.5364, -0.0856], [0.4131, 0.4247, -0.1342], [0.4857, 0.3361, -0.1752], [0.521, 0.2589, -0.2018], [0.5757, 0.4802, -0.0645], [0.6523, 0.4818, -0.1236], [0.5556, 0.5078, -0.1379], [0.5159, 0.5054, -0.1381], [0.5909, 0.5579, -0.0435], [0.6466, 0.5619, -0.1041], [0.5288, 0.5767, -0.1045], [0.5286, 0.5578, -0.0943], [0.5967, 0.6318, -0.0351], [0.6502, 0.6384, -0.0963], [0.5465, 0.6386, -0.071], [0.5377, 0.6177, -0.0423], [0.597, 0.6943, -0.0339], [0.6417, 0.7032, -0.0623], [0.5653, 0.6942, -0.0396], [0.5425, 0.6774, -0.0171]]]}, "victory": {"aspect": 0.9448, "hands": [[[0.4786, 0.8039, -0.0], [0.405, 0.6987, -0.0619], [0.3825, 0.5851, -0.0886], [0.4765, 0.5251, -0.1166], [0.5764, 0.4984, -0.1403], [0.4504, 0.4481, -0.0185], [0.4297, 0.3175, -0.0608], [0.4154, 0.2367, -0.0949], [0.4149, 0.1634, -0.1186], [0.5342, 0.4581, -0.0241], [0.5565, 0.298, -0.0677], [0.5688, 0.2072, -0.0981], [0.5812, 0.1336, -0.1157], [0.6034, 0.5032, -0.0406], [0.6345, 0.4287, -0.1193], [0.5854, 0.5129, -0.1342], [0.5483, 0.5797, -0.1221], [0.663, 0.5688, -0.0624], [0.6822, 0.5051, -0.1237], [0.6351, 0.5574, -0.1222], [0.5987, 0.6093, -0.1072]]]}}
ok = fail = 0
failed = []
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    if not cond:
        failed.append(name)
    if not cond:
        print("FAIL " + name + (f"  ({extra})" if extra else ""))

class Pt:
    def __init__(s, x, y, z=0.0): s.x, s.y, s.z = x, y, z
class FakeMouse:
    def __init__(s): s.position, s.clicks, s.events = (500, 400), [], []
    def click(s, b, n=1): s.clicks.append(b)
    def press(s, b): s.events.append(("press", b))
    def release(s, b): s.events.append(("release", b))
class FakeKB:
    def __init__(s): s.log = []
    def press(s, k): s.log.append(("down", k))
    def release(s, k): s.log.append(("up", k))
wheels = []

def fresh():
    g = G.Gestures.__new__(G.Gestures)
    g.mouse = FakeMouse(); g.pointer = G.Pointer(g.mouse); g.keys = G._Keys(FakeKB())
    g.screen, g.mode, g.speed, g.said, g.on_thumb = (1920, 1080), "relative", 1.0, [], None
    g.notify = g.said.append
    g._reset_state(); wheels.clear()
    return g

A = 4 / 3
def hand(cx=0.6, cy=0.6, fingers="1111", thumb="out", pinch=None, turn=0.0, L=0.16, hold=None, slide=None):
    """A synthetic right hand, palm to the camera, in the mirrored picture. fingers: index..pinky, 1 = up, 0 = curled."""
    th = math.radians(turn)
    up, side = (math.sin(th), -math.cos(th)), (math.cos(th), math.sin(th))  # side points to the little finger
    def at(o, u, s):  # o = (x, y) in scaled space
        return (o[0] + (up[0] * u + side[0] * s) * L, o[1] + (up[1] * u + side[1] * s) * L)
    W = (cx * A, cy)
    pts = [W] + [None] * 20
    names = ["index", "middle", "ring", "pinky"]
    for n, (f, s0) in enumerate(zip(names, (-0.3, -0.05, 0.18, 0.38))):
        mcp = at(W, 1.0 if f != "pinky" else 0.9, s0)
        if pinch == f:  # bent towards the thumb
            pip = at(mcp, 0.35, 0); dip = at(pip, 0.1, -0.08); tip = at(dip, 0.0, -0.02)
        elif fingers[n] == "1":
            pip = at(mcp, 0.42, 0); dip = at(pip, 0.25, 0); tip = at(dip, 0.22, 0)
        else:
            pip = at(mcp, 0.25, 0); dip = at(mcp, 0.1, 0); tip = at(mcp, -0.05, 0)
        i = G._MCP[f]
        pts[i:i + 4] = [mcp, pip, dip, tip]
    pts[1] = at(W, 0.25, -0.35); pts[2] = at(W, 0.45, -0.6)
    if slide is not None:  # the thumb tip on the side of the index finger, this far along it
        b, e = pts[5], pts[8]
        pts[4] = (b[0] + slide * (e[0] - b[0]) - 0.1 * L, b[1] + slide * (e[1] - b[1]))
        pts[3] = ((pts[2][0] + pts[4][0]) / 2, (pts[2][1] + pts[4][1]) / 2)
    elif pinch or hold:
        t = pts[G._TIP[pinch or hold]]; pts[4] = (t[0] - 0.01 * L, t[1] + 0.01 * L); pts[3] = ((pts[2][0] + pts[4][0]) / 2, (pts[2][1] + pts[4][1]) / 2)
    elif thumb == "out":
        pts[3] = at(W, 0.6, -0.85); pts[4] = at(W, 0.75, -1.05)
    else:  # tucked across the palm
        pts[3] = at(W, 0.55, -0.35); pts[4] = at(W, 0.6, -0.1)
    return [Pt(x / A, y) for x, y in pts]

def real(name, i=0, dx=0.0, flip=False):
    pts = REAL[name]["hands"][i]
    return [Pt(x + dx, (1 - y) if flip else y, z) for x, y, z in pts], REAL[name]["aspect"]

def run(g, frames, t0=0.0, fps=30):
    t = t0
    for f in frames:
        g._hands(f if isinstance(f, list) and (not f or isinstance(f[0], list)) else [f], A, t)
        t += 1 / fps
    return t



def test_two_hands_and_new_moves(tmp=None):
    real_wheel, real_drag = G._wheel, G._drag_to
    G._wheel = lambda units, sideways: wheels.append((units, sideways))
    G._drag_to = lambda x, y: None
    try:
        _scenario()
    finally:
        G._wheel, G._drag_to = real_wheel, real_drag
    assert not failed, failed


def _scenario():
    global g, kb, t
    # --- real pictures
    g = fresh()
    for name, want in (("pointing_up", "point"), ("victory", "scroll"), ("fist", "idle"), ("thumb_up", "idle")):
        h, a = real(name); g._up = dict.fromkeys(G._TIP, False)
        p = g._points(h, a); pose = g._classify(p)[0]
        check(f"real {name}: pose {want}", pose == want, pose)
    h, a = real("thumb_up"); g._up = dict.fromkeys(G._TIP, False); p = g._points(h, a); g._classify(p)
    check("real thumb_up: thumbs up", g._thumb_way(p) == "up", g._thumb_way(p))
    h, a = real("thumb_up", flip=True); p = g._points(h, a)
    check("real thumb_up upside down: thumbs down", g._thumb_way(p) == "down", g._thumb_way(p))
    for name in ("fist", "pointing_up", "victory"):
        h, a = real(name); p = g._points(h, a)
        check(f"real {name}: not a thumbs up/down", g._thumb_way(p) is None, g._thumb_way(p))
    for name in ("victory", "fist", "pointing_up"):
        g = fresh(); h, a = real(name)
        for k in range(10): g._hands([h], a, k / 30)
        check(f"real {name} held: no clicks", not g.mouse.clicks and not g.keys.kb.log, g.mouse.clicks)

    # --- synthetic sanity
    g = fresh(); g._up = dict.fromkeys(G._TIP, False)
    check("synthetic open palm: all fingers up", all(g._fingers(g._points(hand(), A), dict.fromkeys(G._TIP, False)).values()))
    check("synthetic point pose", g._classify(g._points(hand(fingers="1000", thumb="in"), A))[0] == "point")

    # --- ring / little finger pinch
    g = fresh(); run(g, [hand()] * 5 + [hand(pinch="ring")] * 8 + [hand()] * 5)
    check("ring pinch = one middle click", g.mouse.clicks == [Button.middle], g.mouse.clicks)
    g = fresh(); run(g, [hand()] * 5 + [hand(pinch="pinky")] * 8 + [hand()] * 5)
    check("little-finger pinch = one Back", g.mouse.clicks == [Button.x1], g.mouse.clicks)
    g = fresh(); run(g, [hand()] * 5 + [hand(fingers="1100", hold="ring")] * 8)
    check("V with the thumb holding the ring finger: no click", not g.mouse.clicks, g.mouse.clicks)
    g = fresh(); run(g, [hand()] * 5 + [hand(pinch="index")] * 4 + [hand()] * 5)
    check("index pinch still a left click", g.mouse.clicks == [Button.left], g.mouse.clicks)
    g = fresh(); run(g, [hand()] * 5 + [hand(pinch="middle")] * 6 + [hand()] * 5)
    check("middle pinch still a right click", g.mouse.clicks == [Button.right], g.mouse.clicks)

    # --- palm swipe = Alt+Tab
    g = fresh(); kb = g.keys.kb
    fr = [hand(cx=0.35)] * 5 + [hand(cx=0.35 + 0.03 * i) for i in range(1, 8)] + [hand(cx=0.56)] * 5  # 0.21 in 0.23 s, then still
    t = run(g, fr)
    check("fast open-palm swipe opens Alt+Tab", kb.log[:3] == [("down", Key.alt), ("down", Key.tab), ("up", Key.tab)], kb.log[:3])
    check("  pose: choosing a window", g._pose == "switch")
    t = run(g, [hand(cx=0.56)] * 12, t)   # settle, reference
    n0 = len(kb.log)
    t = run(g, [hand(cx=0.56 + 0.01 * i) for i in range(1, 16)] + [hand(cx=0.71)] * 3, t)   # +0.15 = about 2 windows
    tabs = [e for e in kb.log[n0:] if e == ("down", Key.tab)]
    check("moving the palm right steps on", len(tabs) == 2 and ("down", Key.shift) not in kb.log[n0:], kb.log[n0:])
    n0 = len(kb.log)
    t = run(g, [hand(cx=0.71 - 0.01 * i) for i in range(1, 8)] + [hand(cx=0.64)] * 3, t)
    check("moving it left steps back (Shift+Tab)", kb.log[n0:n0 + 4] == [("down", Key.shift), ("down", Key.tab), ("up", Key.tab), ("up", Key.shift)], kb.log[n0:])
    check("Alt still held while choosing", Key.alt in g.keys.held)
    t = run(g, [hand(cx=0.64, fingers="0000", thumb="in")] * 3, t)
    check("a fist picks it: Alt let go", kb.log[-1] == ("up", Key.alt) and g._switch is None and not g.keys.held, kb.log[-2:])
    t = run(g, [hand(cx=0.64 - 0.03 * i) for i in range(1, 8)], t)
    check("no new switch straight after (hand coming back)", kb.log[-1] == ("up", Key.alt))
    g = fresh(); kb = g.keys.kb
    run(g, [hand(cx=0.35 + 0.2 * i / 45) for i in range(46)])
    check("slow open-palm move (repositioning): nothing", not kb.log, kb.log)
    g = fresh(); kb = g.keys.kb
    t = run(g, [hand(cx=0.35)] * 5 + [hand(cx=0.35 + 0.03 * i) for i in range(1, 8)] + [hand(cx=0.56)] * 5)
    t = run(g, [[]] * 12, t)
    check("hand lowered while choosing: Alt let go", kb.log[-1] == ("up", Key.alt) and not g.keys.held, kb.log[-1])
    g = fresh(); kb = g.keys.kb
    t = run(g, [hand(cx=0.35)] * 5 + [hand(cx=0.35 + 0.03 * i) for i in range(1, 8)])
    t = run(g, [hand(cx=0.56)] * int(30 * 21), t)
    check("Alt never held more than 20 s", not g.keys.held and g._switch is None)
    g = fresh(); kb = g.keys.kb
    t = run(g, [hand(cx=0.35, fingers="1000", thumb="in")] * 5 + [hand(cx=0.35 + 0.03 * i, fingers="1000", thumb="in") for i in range(1, 8)])
    check("a fast pointing move is just the cursor, no Alt+Tab", not kb.log)

    # --- thumbs
    g = fresh(); got = []; g.on_thumb = lambda yes: got.append(yes) or True
    h, a = real("thumb_up")
    for k in range(30): g._hands([h], a, k / 30)
    check("thumbs up held = one yes", got == [True], got)
    got.clear(); h, a = real("thumb_up", flip=True)
    for k in range(30): g._hands([h], a, 2 + k / 30)
    check("thumbs down held = one no", got == [False], got)
    got.clear(); h, a = real("thumb_up")
    for k in range(10): g._hands([h], a, 5 + k / 30)
    check("thumbs up for a moment only: nothing", got == [], got)
    g = fresh(); g.on_thumb = None; h, a = real("thumb_up")
    for k in range(30): g._hands([h], a, k / 30)
    check("thumbs up with nobody asking: nothing happens", not g.mouse.clicks and not g.keys.kb.log)

    # --- two hands
    L_, R_ = 0.3, 0.7
    def two(left, right): return [left, right]
    g = fresh(); kb = g.keys.kb
    t = run(g, [two(hand(cx=L_), hand(cx=R_, fingers="1000", thumb="in"))] * 5)
    t = run(g, [two(hand(cx=L_, pinch="index"), hand(cx=R_, fingers="1000", thumb="in"))] * 15, t)
    check("second hand pinch held = Ctrl down", Key.ctrl in g.keys.held, kb.log)
    check("  label says Ctrl", g._help_label == "Ctrl", g._help_label)
    check("  the mouse hand is the right one", g._main_xy[0] > 0.5)
    t = run(g, [two(hand(cx=L_, pinch="index"), hand(cx=R_, pinch="index"))] * 4 + [two(hand(cx=L_, pinch="index"), hand(cx=R_))] * 5, t)
    check("  mouse-hand pinch meanwhile = Ctrl+click", g.mouse.clicks == [Button.left] and Key.ctrl in g.keys.held, (g.mouse.clicks, g.keys.held))
    t = run(g, [two(hand(cx=L_), hand(cx=R_))] * 5, t)
    check("  opening the second hand lets go of Ctrl", not g.keys.held and kb.log[-1] == ("up", Key.ctrl), kb.log[-1])
    g = fresh(); kb = g.keys.kb
    t = run(g, [two(hand(cx=L_), hand(cx=R_))] * 5)
    t = run(g, [two(hand(cx=L_, pinch="middle"), hand(cx=R_))] * 5, t)
    check("second hand thumb to middle = Shift held", Key.shift in g.keys.held)
    t = run(g, [two(hand(cx=L_), hand(cx=R_))] * 3, t)
    check("  and let go", not g.keys.held)
    g = fresh(); kb = g.keys.kb
    t = run(g, [two(hand(cx=L_), hand(cx=R_))] * 5)
    t = run(g, [two(hand(cx=L_, pinch="ring", turn=a), hand(cx=R_)) for a in [0] * 3 + list(range(0, 50, 5))], t)
    ups = kb.log.count(("down", Key.media_volume_up))
    check("second hand ring pinch turned clockwise 45 deg = volume up", ups == 3 and not kb.log.count(("down", Key.media_volume_down)), ups)
    t = run(g, [two(hand(cx=L_, pinch="ring", turn=a), hand(cx=R_)) for a in range(45, -50, -5)], t)
    downs = kb.log.count(("down", Key.media_volume_down))
    check("  turned back past where it began = volume down", downs >= 5, downs)
    g = fresh()
    t = run(g, [two(hand(cx=L_), hand(cx=R_, fingers="1000", thumb="in"))] * 5)
    t = run(g, [two(hand(cx=L_, fingers="1100", thumb="in"), hand(cx=R_, fingers="1000", thumb="in"))] * 3, t)
    t = run(g, [two(hand(cx=L_, cy=0.6 - 0.01 * i, fingers="1100", thumb="in"), hand(cx=R_, fingers="1000", thumb="in")) for i in range(1, 12)], t)
    check("second hand V moved up = scrolling", g.pointer.rate[1] != 0 and g._help_label == "scrolling", g.pointer.rate)
    t = run(g, [two(hand(cx=L_, fingers="0000", thumb="in"), hand(cx=R_, fingers="1000", thumb="in"))] * 3, t)
    check("  stops when the V ends", g.pointer.rate == (0.0, 0.0))

    # --- no zoom gesture any more: both hands pinching = Ctrl held + an ordinary click
    g = fresh(); wheels.clear()
    t = run(g, [two(hand(cx=0.4), hand(cx=0.6))] * 5)
    t = run(g, [two(hand(cx=0.4, pinch="index"), hand(cx=0.6, pinch="index"))] * 3, t)
    t = run(g, [two(hand(cx=0.4 - 0.008 * i, pinch="index"), hand(cx=0.6 + 0.008 * i, pinch="index")) for i in range(1, 16)], t)
    check("both hands pinching and pulling apart: no zoom (no Ctrl + wheel)", not wheels, wheels[:3])
    t = run(g, [two(hand(cx=0.28), hand(cx=0.72))] * 5, t)
    check("  Ctrl let go afterwards", not g.keys.held, g.keys.held)

    # --- no pause gesture any more: both open palms held still do nothing
    g = fresh()
    t = run(g, [two(hand(cx=0.3), hand(cx=0.7))] * 40)
    t = run(g, [hand(cx=0.6)] * 3 + [hand(cx=0.6, pinch="ring")] * 5 + [hand(cx=0.6)] * 3, t)
    check("both palms up: nothing paused, a pinch still clicks", g.mouse.clicks == [Button.middle] and not g.said, (g.mouse.clicks, g.said))

    # --- the mouse hand dropping out leaves the other hand as it was
    g = fresh(); kb = g.keys.kb
    t = run(g, [two(hand(cx=L_), hand(cx=R_))] * 5 + [two(hand(cx=L_, pinch="index"), hand(cx=R_))] * 15)
    t = run(g, [hand(cx=L_, pinch="index")] * 6, t)
    check("mouse hand gone a moment: the other still holds Ctrl, not clicking", Key.ctrl in g.keys.held and not g.mouse.clicks, g.mouse.clicks)
    t = run(g, [hand(cx=L_, pinch="index")] * 60, t)
    check("  after a while alone it becomes the mouse hand (Ctrl let go)", Key.ctrl not in g.keys.held, g.keys.held)

    # --- the picture
    from claude_voice import camview
    import numpy as np
    pic = camview.draw(np.zeros((480, 640, 3), np.uint8), [hand(cx=0.3), hand(cx=0.7)], "switch", 240, "Ctrl")
    check("corner picture draws two hands", pic.shape[1] == 240 and pic[..., 3].max() > 0)
    check("corner picture with one hand (old call) still works", camview.draw(None, hand(), "point", 200).shape[1] == 200)
    # --- old one-hand moves unchanged
    g = fresh()
    run(g, [hand(cx=0.5 + 0.004 * i, fingers="1000", thumb="in") for i in range(30)])
    check("pointing still moves the cursor", g.pointer.target and g.pointer.target[0] > 520, g.pointer.target)
    g = fresh()
    run(g, [hand(fingers="1100", thumb="in")] * 3 + [hand(cy=0.6 - 0.006 * i, fingers="1100", thumb="in") for i in range(20)])
    check("one-hand V still scrolls", g.pointer.rate[1] != 0, g.pointer.rate)
    g = fresh()
    t = run(g, [hand(fingers="1000", thumb="in")] * 3 + [hand(pinch="index")] * 25)
    t = run(g, [hand(cx=0.6 + 0.004 * i, pinch="index") for i in range(15)] + [hand()] * 8, t)
    check("one-hand pinch-hold drag still works", ("press", Button.left) in g.mouse.events and ("release", Button.left) in g.mouse.events, g.mouse.events)

    # --- a wave, and a swipe that only bounces back a little
    g = fresh(); kb = g.keys.kb; waves = []; g.on_wave = lambda: waves.append(1)
    t = run(g, [hand(cx=0.5)] * 5 + [hand(cx=0.5 + 0.07 * math.sin(i / 30 * 2 * math.pi * 2.5)) for i in range(40)] + [hand(cx=0.5)] * 10)
    check("open palm shaken side to side = one wave", waves == [1], waves)
    check("  and no Alt+Tab", not kb.log, kb.log)
    check("  label: Hi!", g._flash[0] == "wave")
    g = fresh(); kb = g.keys.kb; g.on_wave = lambda: waves.append(2)
    t = run(g, [hand(cx=0.35)] * 5 + [hand(cx=0.35 + 0.03 * i) for i in range(1, 8)] + [hand(cx=0.55)] * 2 + [hand(cx=0.54)] * 6)
    check("a swipe that settles back a little is still Alt+Tab", ("down", Key.alt) in kb.log and 2 not in waves, kb.log)
    g = fresh(); kb = g.keys.kb
    t = run(g, [hand(cx=0.35)] * 5 + [hand(cx=0.35 + 0.03 * i) for i in range(1, 8)])
    check("Alt+Tab waits for the swipe to stop", not kb.log)

    # --- counting fingers on the second hand
    def counted(fingers, thumb="in", right=None, frames=30, moving=False):
        g = fresh()
        right = right or hand(cx=0.72, fingers="1000", thumb="in")
        run(g, [two(hand(cx=0.3 + (0.004 * i if moving else 0), fingers=fingers, thumb=thumb), right) for i in range(frames)])
        return [k for d, k in g.keys.kb.log if d == "down"], g
    for fingers, thumb, want in (("1000", "in", [Key.media_play_pause]), ("1110", "in", [Key.cmd, Key.tab]),
                                 ("1111", "in", [Key.cmd, "d"]), ("1111", "out", [Key.media_volume_mute])):
        got, g = counted(fingers, thumb)
        check(f"second hand {fingers.count('1') + (thumb == 'out')} fingers held = {want}", got == want, got)
    got, g = counted("1000", frames=15)
    check("  held only half a second: nothing", got == [], got)
    got, g = counted("1110", moving=True)
    check("  moving: nothing", got == [], got)
    got, g = counted("1000", frames=90)
    check("  held on: only once", got == [Key.media_play_pause], got)
    got, g = counted("1111", "out", right=hand(cx=0.72))
    check("  5 with the other palm open too: still its shortcut", got == [Key.media_volume_mute], got)
    real_setting = G.config.setting
    G.config.setting = lambda name, default=None: {"3": "ctrl+shift+t"} if name == "gesture_shortcuts" else default
    try:
        got, g = counted("1110")
    finally:
        G.config.setting = real_setting
    check("  your own shortcut from settings", got == [Key.ctrl, Key.shift, "t"], got)
    try:
        G._combo("ctrl+nope"); bad = False
    except ValueError:
        bad = True
    check("  unknown key names are refused", bad)

    # --- thumb slid along the index finger: fine scroll
    g = fresh(); wheels.clear()
    t = run(g, [two(hand(cx=0.3, fingers="1000", slide=0.15), hand(cx=0.72, fingers="1000", thumb="in"))] * 3)
    t = run(g, [two(hand(cx=0.3, fingers="1000", slide=0.15 + 0.03 * i), hand(cx=0.72, fingers="1000", thumb="in")) for i in range(16)], t)
    up = sum(u for u, s in wheels)
    check("thumb slid up the finger = fine scroll up", up > 0 and g._help_label == "fine scroll", (up, g._help_label))
    t = run(g, [two(hand(cx=0.3, fingers="1000", slide=0.6 - 0.03 * i), hand(cx=0.72, fingers="1000", thumb="in")) for i in range(16)], t)
    check("  and back down = scroll down", sum(u for u, s in wheels) < up)
    check("  no Ctrl, no shortcut while sliding", not g.keys.kb.log, g.keys.kb.log)
