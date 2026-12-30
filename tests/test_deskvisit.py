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
    assert d.played[0].left_x > 480  # she comes in from the right, the side she left by
    assert not m.go_desk()  # once at a time
    m.trick("come")  # "come back"
    assert d.left == 1 and m.at_desk  # she walks off its screens first...
    m.back_from_desk(-1)  # ...and the link says she's out (on the left)
    assert not m.at_desk and m.root.shown and m.x == m.wa[0] + m.half and m.hops == [5]


def test_no_hop_when_not_free(tmp=None):
    for d in (Desk(linked=False), Desk(busy="video"), None):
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
