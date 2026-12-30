"""Juniper hopping over to the desk mascot and back, and the voice commands for it: a pretend critter, link and
search, so no window, port or file is touched."""

import types

from claude_voice import app, local_commands
from tests.test_edges import mascot


class Win:
    def __init__(self):
        self.shown = True

    def withdraw(self):
        self.shown = False

    def deiconify(self):
        self.shown = True


class Desk:
    def __init__(self, linked=True, busy=""):
        self.linked, self.busy, self.small, self.played, self.left = linked, busy, False, [], 0
        self.showing, self.walker, self.ended = busy if busy in ("video", "tab") else "", None, 0

    def end_visit(self):
        self.ended += 1

    def play(self, show):
        self.played.append(show)
        return ""

    def leave(self):
        self.left += 1


def critter(desk):
    m = mascot()
    m.root, m.bubble, m.bubble_shown = Win(), Win(), False
    m.desk, m.at_desk, m.housed, m.hidden, m.emotion, m.did = desk, False, False, False, "neutral", {}
    m.placed = m.shown_key = None
    m.hops = []
    m._hop = m.hops.append
    m._set_activity = lambda name, secs: setattr(m, "activity", name)
    return m


def test_hops_over_and_back(tmp=None):
    d = Desk()
    m = critter(d)
    m.x = 1800.0  # nearer the right side
    assert m.go_desk()
    assert m.at_desk and not m.root.shown and m.activity == "desk" and d.played[0].kind == "visit"
    assert d.played[0].enter == -1  # the desk mascot is to the right: in by its left edge, nearer the PC
    assert not m.go_desk()  # once at a time
    m.trick("come")  # "come back"
    assert d.left == 1 and m.at_desk  # she walks off its screens first...
    m.back_from_desk(1)  # ...and the link says she's out (back in at the PC screen's right edge)
    assert not m.at_desk and m.root.shown and m.x == m.wa[2] - m.half and m.hops == [5]


def test_no_hop_when_not_free(tmp=None):
    for d in (Desk(linked=False), Desk(busy="video"), Desk(busy="visit"), None):
        m = critter(d)
        assert not m.go_desk() and m.root.shown
    m = critter(Desk(linked=False))
    m.trick("desk")
    assert m.said and "plugged in" in m.said[-1]


def test_desk_back_when_here_does_nothing(tmp=None):
    m = critter(Desk())
    m.get_down = lambda: (_ for _ in ()).throw(AssertionError("shouldn't move"))
    m.trick("desk_back")


def commands(desk_busy="", found=()):
    lc = object.__new__(local_commands.LocalCommands)
    calls, tricks = [], []
    lc.desk = lambda act: calls.append(act) or "ok"
    lc.desk_busy = lambda: desk_busy
    lc._mascot = lambda trick, say: tricks.append(trick) or say
    lc._keys = lambda combo, say: calls.append(("keys", combo)) or "keys"
    real = local_commands._search_files
    local_commands._search_files = lambda q, limit=5, budget=4.0: [local_commands.Path(p) for p in found]
    return lc, calls, tricks, real


def rules_only(lc):
    """Run LocalCommands' rule table on lc without the rest of __init__ (keyboard, mouse, screen)."""
    fake_actions = types.SimpleNamespace(keyboard=None)
    real_mouse = local_commands.Mouse
    local_commands.Mouse = lambda: None
    try:
        desk, busy, mascot_fn, keys = lc.desk, lc.desk_busy, lc._mascot, lc._keys
        local_commands.LocalCommands.__init__(lc, fake_actions, None, lambda q: False, None, "", lambda t: None)
        lc.desk, lc.desk_busy, lc._mascot, lc._keys = desk, busy, mascot_fn, keys
    finally:
        local_commands.Mouse = real_mouse


def test_voice_commands(tmp=None):
    lc, calls, tricks, real = commands(found=["C:/Users/x/Videos/cats.mp4", "C:/Users/x/Videos/cats.txt"])
    try:
        rules_only(lc)
        assert lc.handle("go to the desk mascot") == "Off I go!" and tricks == ["desk"]
        assert lc.handle("play cats on the robot") == "ok"
        assert calls[-1] == {"type": "desk", "op": "video", "path": str(local_commands.Path("C:/Users/x/Videos/cats.mp4"))}
        lc.handle("stop the video")  # nothing on the desk: the ordinary media key
        assert calls[-1] == ("keys", "playpause")
        lc.desk_busy = lambda: "video"
        lc.handle("stop the video")
        assert calls[-1] == {"type": "desk", "op": "stop"}
    finally:
        local_commands._search_files = real


def test_play_finds_only_videos(tmp=None):
    lc, calls, tricks, real = commands(found=["C:/Users/x/Documents/cats.pdf"])
    try:
        rules_only(lc)
        assert "couldn't find a video" in lc.handle("play cats on the desk mascot")
        assert not calls
    finally:
        local_commands._search_files = real


def test_dropped_onto_its_screens(tmp=None):
    d = Desk()
    m = critter(d)
    m.deskdisplay = types.SimpleNamespace(area=lambda: (1920, 840, 2400, 1080))
    m.grab, m.trail, m.mode = (0, 0, 0, 0), [], "held"
    m._release(types.SimpleNamespace(x_root=1920 + 300, y_root=840 + 100))  # let go over the right screen
    assert m.at_desk and not m.root.shown and d.played and d.played[0].mode == "fall"
    w = d.played[0]
    assert abs(w.x + w.w / 2 - (300 - 240 + 280)) < 1  # where you let go, in desk pixels


def test_carried_back_from_its_screens(tmp=None):
    from claude_voice.deskshow import DeskWalker

    d = Desk()
    m = critter(d)
    m.deskdisplay = types.SimpleNamespace(area=lambda: (1920, 840, 2400, 1080))
    m.at_desk = True
    d.walker = w = DeskWalker(enter=-1, drop_at=(100, 120))
    w.tick(0.0)
    m._wake = lambda *a: None
    m._desk_mouse("down", types.SimpleNamespace(x_root=1920 + 100, y_root=840 + 120))
    assert m.desk_drag and w.mode == "held"
    m._desk_mouse("drag", types.SimpleNamespace(x_root=1920 + 120, y_root=840 + 110))
    m._desk_mouse("up", types.SimpleNamespace(x_root=900, y_root=500))  # let go over the PC screen
    assert not m.at_desk and d.ended == 1 and m.root.shown and m.mode == "air" and (m.x, m.y) == (900, 500)
