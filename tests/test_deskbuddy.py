"""The desk mascot link (deskbuddy.py), with a pretend board: no real port is opened."""

import ctypes

from claude_voice import deskbuddy as db


class FakeBoard:
    """A port whose board answers J? like the DeskMascot sketch (or doesn't, if it runs another sketch)."""

    def __init__(self, name, mascot=True, fail_after=None):
        self.name, self.mascot, self.fail_after = name, mascot, fail_after
        self.lines, self.out, self.closed = [], b"", False

    def write(self, data):
        if self.fail_after is not None and len(self.lines) >= self.fail_after:
            raise OSError(31, "write failed")
        for line in data.decode().splitlines():
            self.lines.append(line)
            if line == "J?" and self.mascot:
                self.out += b"DESKMASCOT JUNIPER 1\r\n"

    def read(self):
        out, self.out = self.out, b""
        return out

    def close(self):
        self.closed = True


class Rig:
    def __init__(self, mascot=True, fail_after=None):
        self.t, self.build = 100.0, False
        self.s = {"astate": "idle", "activity": "idle", "loud": None}
        self.boards = []

        def open_port(name):
            b = FakeBoard(name, mascot, fail_after)
            self.boards.append(b)
            return b

        self.buddy = db.DeskBuddy(lambda: dict(self.s), open_port=open_port, ports=lambda: ["COM10"],
                                  is_building=lambda: self.build, clock=lambda: self.t, pause=lambda s: None)

    def run(self, seconds=0.0, dt=0.13):
        end = self.t + seconds
        self.buddy.step()
        while self.t < end:
            self.t += dt
            self.buddy.step()

    @property
    def sent(self):
        return [l for b in self.boards for l in b.lines]


def test_links_and_follows_her_state(tmp=None):
    r = Rig()
    r.run()
    assert r.buddy.linked and r.sent[0] == "J?"
    r.run(0.3)
    assert r.sent[-1] == "Ji"  # linked: the board flashes JUNIPER
    r.s["astate"] = "thinking"
    r.run(0.2)
    assert r.sent[-1] == "Jt"
    r.s.update(astate="speaking", loud=0.5)
    r.run(0.2)
    assert r.sent[-1] == "Js6"
    r.s["loud"] = None  # a voice whose loudness isn't known: the board bounces by itself
    r.run(0.2)
    assert r.sent[-1] == "Js"
    r.s.update(astate="idle", activity="sleep")
    r.run(0.2)
    assert r.sent[-1] == "Jz"
    n = len(r.sent)
    r.run(4.5)  # a lasting state is said again every few seconds, not every pass
    assert r.sent[n:].count("Jz") == 1


def test_voice_level_is_rate_limited(tmp=None):
    r = Rig()
    r.run(0.3)
    r.s.update(astate="speaking", loud=0.1)
    n = len(r.sent)
    for i in range(20):  # the level changes every pass
        r.s["loud"] = (i % 2) * 0.6 + 0.1
        r.t += 0.05
        r.buddy.step()
    sends = [l for l in r.sent[n:] if l.startswith("Js")]
    assert 4 <= len(sends) <= 10, sends  # about 8 a second at most, over 1 s


def test_other_sketch_is_left_alone(tmp=None):
    r = Rig(mascot=False)
    r.run(2)
    assert not r.buddy.linked
    assert set(r.sent) == {"J?"} and r.boards[0].closed  # only ever the question
    n = len(r.boards)
    r.run(30)
    assert len(r.boards) == n  # not asked again for a minute


def test_lets_go_while_the_ide_builds(tmp=None):
    r = Rig()
    r.run(0.5)
    r.build = True
    r.run(0.6)
    assert not r.buddy.linked and r.boards[0].closed and r.sent[-1] == "J0"
    r.build = False
    r.run(5)
    assert len(r.boards) == 1  # still hands off just after the build
    r.run(10)
    assert r.buddy.linked and len(r.boards) == 2


def test_subtitles_and_moods(tmp=None):
    r = Rig()
    r.run(0.3)
    r.buddy.on_event("speaking", "Oh \u201chello\u201d \u2014 it\u2019s me\u2026 and this sentence is far too long for that tiny round screen")
    r.buddy.on_event("mood", "excited")
    r.buddy.on_event("heard", "ignored")
    r.run()
    i = r.sent.index("X")
    j = r.sent.index("Y", i)
    text = "".join(l[1:] for l in r.sent[i + 1:j])
    assert all(l.startswith("W") and len(l) <= 20 for l in r.sent[i + 1:j])
    assert text.startswith("Oh \"hello\" - it's me... and") and text.endswith("...") and len(text) <= 70
    assert text.isascii() and "Je" in r.sent[j:]
    r.s["activity"] = "dizzy"
    r.run(0.2)
    assert "Jd" in r.sent


def test_write_failure_lets_go(tmp=None):
    r = Rig(fail_after=2)
    r.run(0.3)
    r.s["astate"] = "thinking"
    r.run(0.5)
    assert not r.buddy.linked and r.boards[0].closed
    r.run(6)
    assert len(r.boards) >= 2  # looks again a little later


def test_windows_structures(tmp=None):
    assert ctypes.sizeof(db._DCB) == 28
    assert isinstance(db.find_ports(), list)  # reads the registry only
    assert db.building({"no-such-tool.exe"}) is False
    assert db.building({"python.exe"}) is True  # this very test
    try:
        db.SerialPort("COM250")  # no such port
        raise AssertionError("opened a port that isn't there")
    except OSError:
        pass
