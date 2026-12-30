"""The desk mascot link (deskbuddy.py), with a pretend board: no real port is opened."""

import ctypes

from claude_voice import deskbuddy as db


class FakeBoard:
    """A port whose board answers J? like the DeskMascot sketch (or doesn't, if it runs another sketch)."""

    def __init__(self, name, mascot=True, fail_after=None):
        self.name, self.mascot, self.fail_after = name, mascot, fail_after
        self.lines, self.out, self.closed = [], b"", False
        self.buf, self.pixels, self.frames, self.ack, self.poses = b"", 0, [], True, []

    def write(self, data):
        if self.fail_after is not None and len(self.lines) >= self.fail_after:
            raise OSError(31, "write failed")
        self.buf += data
        while self.buf:
            if self.pixels:  # a frame's pixels, like the sketch's zRead
                take = min(self.pixels, len(self.buf))
                self.frames[-1][1] += self.buf[:take]
                self.buf, self.pixels = self.buf[take:], self.pixels - take
                if not self.pixels and self.ack and self.frames[-1][0] != "Q":
                    self.out += b"z\r\n"
                continue
            if b"\n" not in self.buf:
                break
            raw, self.buf = self.buf.split(b"\n", 1)
            line = raw.decode("latin-1").replace("\r", "")  # like the sketch: only \r and \n end a line
            if not line:
                continue
            self.lines.append(line)
            if line == "J?" and self.mascot:
                self.out += b"DESKMASCOT JUNIPER 1\r\n"
            if line.startswith("Q"):  # her pose: palette and colour numbers follow
                w, h, n = map(int, line[1:].split(","))
                self.poses.append((w, h, n))
                self.pixels = n * 2 + w * h
                self.frames.append(["Q", b""])
                self.ack_next = False
                continue
            if line.startswith("Z") and line[1] not in "et":
                m, xl, xr, y, w, h, f, sc, clr = map(int, line[1:].split(","))
                assert w * sc <= 240 and h * sc <= 240 and w * (1 if f else 2) <= 480, line
                self.frames.append([line, b""])
                self.pixels = w * h * (1 if f else 2)

    def read(self):
        out, self.out = self.out, b""
        return out

    def close(self):
        self.closed = True


class Rig:
    def __init__(self, mascot=True, fail_after=None, tmp=None, assistant=None):
        self.t, self.build = 100.0, False
        self.s = {"astate": "idle", "activity": "idle", "loud": None}
        self.boards = []

        def open_port(name):
            b = FakeBoard(name, mascot, fail_after)
            self.boards.append(b)
            return b

        self.ended = []
        self.buddy = db.DeskBuddy(lambda: dict(self.s), open_port=open_port, ports=lambda: ["COM10"],
                                  on_show_end=self.ended.append,
                                  is_building=lambda: self.build, clock=lambda: self.t, pause=lambda s: None,
                                  get_assistant=lambda: assistant,
                                  code_file=(tmp / "desk_code.txt") if tmp else None)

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


# -- the phone page's chat, through the board --
class FakeJuniper:
    def __init__(self, reply="Hi! Sure.", ask=None):
        self.reply, self.ask, self.got = reply, ask, []

    def ask_remote(self, text, channel):
        self.got.append(text)
        if self.ask:
            self.yes = channel.confirm(self.ask)
        channel.say(self.reply)


def phone(r, *lines):
    r.boards[-1].out += b"".join(b"P" + l.encode() + b"\r\n" for l in lines)


def chat(r, code, text):
    phone(r, "A" + code, *("B" + text[i:i + 19] for i in range(0, len(text), 19)), "E")


def wait_reply(r, most=4.0):
    import time as _t
    end = _t.time() + 5
    while _t.time() < end:
        r.run(0.3)
        if "R2" in r.sent:
            r.run(1.0)  # let the outbox drain
            return
        _t.sleep(0.01)


def got_reply(r):
    data, out = b"", []
    for l in r.sent:
        if l == "R0":
            data = b""
        elif l.startswith("R+"):
            data += l[2:].encode("latin-1")
        elif l == "R1":
            out.append(data.replace(b"\x1e", b"\n").decode("utf-8"))
    return out


def test_chat_with_the_right_code(tmp):
    j = FakeJuniper("Hello there, this is a reply that is longer than one piece.\nSecond line \u2014 caf\u00e9.")
    r = Rig(tmp=tmp, assistant=j)
    r.run(0.3)
    code = (tmp / "desk_code.txt").read_text().strip() if (tmp / "desk_code.txt").exists() else r.buddy.code
    assert len(code) == 6 and code.isdigit()
    chat(r, code, "what's the weather like where you are today?")
    wait_reply(r)
    assert j.got == ["what's the weather like where you are today?"]
    assert got_reply(r) == ["Hello there, this is a reply that is longer than one piece.\nSecond line \u2014 caf\u00e9."]
    assert all(len(l) <= 20 for l in r.sent)  # the board keeps 20 characters a line
    assert "Y" in r.sent  # also shown as a subtitle


def test_wrong_code_and_lockout(tmp):
    j = FakeJuniper()
    r = Rig(tmp=tmp, assistant=j)
    r.run(0.3)
    code = r.buddy.code
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        chat(r, wrong, "hi")
        r.run(0.5)
    assert r.sent.count("R!code") == 5 and not j.got
    chat(r, code, "hi")  # locked now, even with the right code
    r.run(0.5)
    assert "R!locked" in r.sent and not j.got
    r.t += 601
    chat(r, code, "hi")
    wait_reply(r)
    assert j.got == ["hi"]


def test_no_yes_from_the_desk(tmp):
    j = FakeJuniper("ok", ask="Shall I delete the old files?")
    r = Rig(tmp=tmp, assistant=j)
    r.run(0.3)
    chat(r, r.buddy.code, "clean up")
    wait_reply(r)
    assert j.yes is False
    assert any("Shall I delete" in t and "no for now" in t for t in got_reply(r))


def test_show_code_goes_to_the_eyes_only(tmp):
    r = Rig(tmp=tmp)
    r.run(0.3)
    phone(r, "G")
    r.run(0.3)
    assert r.sent.count("Jk" + r.buddy.code) == 1


def test_clock_set_on_link(tmp=None):
    r = Rig()
    r.run(0.3)
    t = [l for l in r.sent if l.startswith("T")]
    assert len(t) == 1 and int(t[0][1:]) > 1700000000


def test_eyes_follow_her_while_she_moves(tmp=None):
    r = Rig()
    r.s["x"] = 0.5
    r.run(2.0)
    n = len(r.sent)
    r.s["x"] = 0.95
    r.run(0.5)
    looks = [l for l in r.sent[n:] if l.startswith("L")]
    assert looks and looks[-1] == "L9,0"
    n = len(r.sent)
    r.run(3.0)  # she's stopped: the board's own looking takes over again
    assert not [l for l in r.sent[n + 2:] if l.startswith("L")]


def test_new_moods(tmp=None):
    r = Rig()
    r.run(0.3)
    r.buddy.on_event("mood", "sad")
    r.buddy.on_event("mood", "annoyed")
    r.run(0.2)
    assert "Ju" in r.sent and "Ja" in r.sent


def test_wifi_hosts_only_from_hotspot(tmp=None):
    import subprocess

    out = """
Interface: 192.168.137.1 --- 0x12
  Internet Address      Physical Address      Type
  192.168.137.23        aa-bb-cc-dd-ee-ff     dynamic
  192.168.137.255       ff-ff-ff-ff-ff-ff     static
Interface: 10.0.0.5 --- 0x9
  10.0.0.7              11-22-33-44-55-66     dynamic
"""
    real = subprocess.run
    subprocess.run = lambda *a, **k: type("R", (), {"stdout": out})()
    try:
        assert db.wifi_hosts("192.168.1.50") == ["192.168.1.50", "192.168.137.23"]
    finally:
        subprocess.run = real


def test_reset_makes_a_new_code_but_not_too_often(tmp):
    r = Rig(tmp=tmp)
    r.run(0.3)
    old = r.buddy.code
    phone(r, "G1")
    r.run(0.3)
    new = r.buddy.code
    assert r.sent[-1] == "Jk" + new and (tmp / "desk_code.txt").read_text().strip() == new
    phone(r, "G1")  # again at once: shows the same code, no new one
    r.run(0.3)
    assert r.buddy.code == new and r.sent[-1] == "Jk" + new
    r.t += 31
    phone(r, "G1")
    r.run(0.3)
    assert (tmp / "desk_code.txt").read_text().strip() == r.buddy.code


def test_finds_the_board_on_either_usb_interface(tmp=None):
    assert set(db.USB_IDS) >= {"VID_2341&PID_1002&MI_00", "VID_2341&PID_1002&MI_01"}


def test_wifi_link_notices_a_quiet_board(tmp=None):
    import socket
    import time as _t

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    real = db.TCP_PORT
    db.TCP_PORT = srv.getsockname()[1]
    try:
        port = db.TcpPort("127.0.0.1")
        conn, _ = srv.accept()
        conn.sendall(b"fps: 24.0\n")
        _t.sleep(0.05)
        assert port.read() == b"fps: 24.0\n"
        port.heard -= 21  # 21 s of silence
        try:
            port.read()
            assert False, "should have noticed"
        except OSError:
            pass
        port.close()
        conn.close()
    finally:
        db.TCP_PORT = real
        srv.close()


# -- shows on its screens: videos and Juniper visiting --
class FakeVideo:
    """Frames of a pretend video (a cv2.VideoCapture stand-in)."""

    def __init__(self, n=50, fps=25.0):
        import numpy as np

        self.np, self.n, self.fps, self.i, self.released = np, n, fps, 0, False

    def isOpened(self):
        return True

    def get(self, prop):
        return self.fps

    def grab(self):
        self.i += 1
        return self.i <= self.n

    def read(self):
        self.i += 1
        if self.i > self.n:
            return False, None
        img = self.np.zeros((90, 160, 3), self.np.uint8)
        img[:, :, 2] = self.i  # red rises frame by frame (BGR)
        return True, img

    def release(self):
        self.released = True


class FakeSound:
    def __init__(self):
        self.stopped = False

    def poll(self):
        return 0 if self.stopped else None

    def terminate(self):
        self.stopped = True


def test_video_frames_wait_for_the_board(tmp=None):
    from claude_voice.deskshow import VideoShow

    sound = FakeSound()
    r = Rig()
    r.run(0.3)
    v = VideoShow("x.mp4", opener=lambda p: FakeVideo(50), player=lambda p: sound)
    assert r.buddy.play(v) == ""
    b = r.boards[-1]
    b.ack = False  # the board is still drawing: nothing more is sent
    r.run(0.5, dt=0.01)
    assert len(b.frames) == 1
    head, px = b.frames[0]
    assert head == "Z3,0,0,0,120,120,0,2,1" and len(px) == 120 * 120 * 2  # square, 2x, clears first
    b.ack = True
    b.out += b"z\r\n"
    r.run(2.5, dt=0.04)  # 25 fps video, 2.5 s: about 60 frames due, but only 50 in it
    assert 20 < len(b.frames) <= 50
    assert r.buddy.show is None and r.sent[-1] == "Ze" and sound.stopped and v.cap.released
    assert r.ended == [v]


def test_video_drops_frames_to_keep_time(tmp=None):
    from claude_voice.deskshow import VideoShow

    v = VideoShow("x.mp4", opener=lambda p: FakeVideo(250), player=lambda p: None)
    v.next_frame(10.0)
    v.next_frame(12.0)  # the board took two seconds: frame 50 is due, not frame 1
    assert v.index == 50


def test_video_small_over_wifi(tmp=None):
    from claude_voice.deskshow import VideoShow

    v = VideoShow("x.mp4", small=True, opener=lambda p: FakeVideo(5), player=lambda p: None)
    head, px = v.next_frame(0.0)
    assert head == "Z3,0,0,0,80,80,1,3,1" and len(px) == 80 * 80


def test_stop_and_lost_link_end_the_show(tmp=None):
    from claude_voice.deskshow import VideoShow

    sound = FakeSound()
    r = Rig()
    r.run(0.3)
    v = VideoShow("x.mp4", opener=lambda p: FakeVideo(500), player=lambda p: sound)
    r.buddy.play(v)
    r.run(0.3, dt=0.04)
    assert r.buddy.busy == "video"
    r.buddy.stop_show()
    r.run(0.1)
    assert r.buddy.busy == "" and sound.stopped and "Ze" in r.sent and r.ended == [v]
    v2 = VideoShow("x.mp4", opener=lambda p: FakeVideo(500), player=lambda p: FakeSound())
    r.buddy.play(v2)
    r.run(0.2, dt=0.04)
    r.boards[-1].fail_after = 0  # the cable comes out
    r.run(0.3, dt=0.04)
    assert not r.buddy.linked and r.ended == [v, v2] and v2.cap.released


def test_play_needs_the_link(tmp=None):
    from claude_voice.deskshow import VideoShow

    r = Rig(mascot=False)
    r.run(0.3)
    v = VideoShow("x.mp4", opener=lambda p: FakeVideo(5), player=lambda p: FakeSound())
    assert "isn't linked" in r.buddy.play(v) and v.cap.released


def test_juniper_walks_on_its_screens(tmp=None):
    import random

    from claude_voice.deskshow import DeskWalker

    r = Rig()
    r.run(0.3)
    w = DeskWalker(state=lambda: {"astate": "speaking", "emotion": "happy"}, enter=-1, linger=6, rng=random.Random(2))
    r.buddy.play(w)
    r.run(30, dt=0.02)
    b = r.boards[-1]
    assert r.buddy.walker is None and r.ended == [w] and w.exit_side == -1
    places = [l for l in b.lines if l.startswith("O")]
    assert places[0].startswith("O0,") and places[-1] == "O-"  # in on the left screen; gone at the end
    assert any(l.startswith("O1,") for l in places)  # over to the right screen too
    xs = [int(l[1:].split(",")[1]) for l in places if l.startswith("O0,")]
    assert max(abs(a - c) for a, c in zip(xs, xs[1:])) <= 4  # smooth: a few pixels a step
    assert b.poses and all(p == (26, 19, p[2]) and p[2] <= 32 for p in b.poses)
    assert len(b.poses) < len(places)  # a pose goes once; after that only where she is


def test_visit_cut_short_and_carried_off(tmp=None):
    from claude_voice.deskshow import DeskWalker

    r = Rig()
    r.run(0.3)
    w = DeskWalker(enter=-1, linger=60)
    r.buddy.play(w)
    r.run(3, dt=0.02)
    r.buddy.leave()
    r.run(8, dt=0.02)
    assert r.buddy.walker is None and r.ended == [w]  # walked off well before a minute
    w2 = DeskWalker(enter=-1, linger=60)
    r.buddy.play(w2)
    r.run(1, dt=0.02)
    r.buddy.end_visit()  # picked up and carried back to the PC screen
    r.run(0.1)
    assert r.buddy.walker is None and r.ended == [w] and r.sent[-1] == "O-"


def test_picked_up_and_dropped(tmp=None):
    from claude_voice.deskshow import DeskWalker

    w = DeskWalker(enter=-1, linger=60)
    w.tick(0.0)
    w.grab(300, 60)
    assert w.mode == "held" and w.hit(300, 60)
    w.drag(400, 80)
    w.tick(0.05)
    assert w.placements()[1] is not None and w.sprite(0.05)[0] and dict(w.sprite(0.05)[0])["legs"] == "dangle"
    w.drop()
    t = 0.05
    while w.mode == "fall":
        t += 0.02
        w.tick(t)
    assert w.y == w.FLOOR and abs(w.x + w.w / 2 - 400) < 1  # fell straight down where you let go


def test_with_a_page_up_she_stays_under_the_small_eyes(tmp=None):
    import random

    from claude_voice.deskshow import GAP, SCREEN, DeskWalker

    tab = [True]
    w = DeskWalker(enter=-1, linger=1, tab=lambda: tab[0], rng=random.Random(4))
    t = 0.0
    for _ in range(3000):
        t += 0.02
        assert w.tick(t)  # a page is up: she doesn't leave
    lo, hi = SCREEN + GAP + 78 - w.w / 2, SCREEN + GAP + 162 - w.w / 2
    assert lo - 1 <= w.x <= hi + 1 and w.sc == w.TAB_SCALE
    assert w.placements()[0] is None and w.placements()[1] is not None  # never over the page
    tab[0] = False
    while w.tick(t) and t < 200:
        t += 0.02
    assert t < 200  # the page closed: she heads back


class FakeTab:
    """A page in the small browser, without Chrome."""

    def __init__(self):
        import numpy as np

        self.frame, self.alive, self.thread, self.url, self.title = np.zeros((240, 240, 3), np.uint8), True, object(), "https://x.test", "X"
        self.closed = False

    def close(self):
        self.closed, self.alive = True, False


def test_page_sends_only_what_changed(tmp=None):
    from claude_voice.deskbrowser import TabShow

    r = Rig()
    r.run(0.3)
    page = FakeTab()
    page.frame[:] = 255  # a white page
    cur = [None]
    tab = TabShow(page, cursor=lambda: cur[0])
    r.buddy.play(tab)
    r.run(3, dt=0.01)
    b = r.boards[-1]
    assert "Zt1" in b.lines
    sent = sum(len(px) for h, px in b.frames if h.startswith("Z1"))
    assert sent == 240 * 240 * 2  # the whole page once...
    assert all(len(px) <= tab.budget for h, px in b.frames if h.startswith("Z1"))
    n = len(b.frames)
    r.run(1, dt=0.01)
    assert len(b.frames) == n  # ...and nothing while it sits still
    page.frame[100:110, 50:60] = 0  # a button lights up
    r.run(0.3, dt=0.01)
    assert len(b.frames) == n + 1 and b.frames[-1][0] == "Z1,50,0,100,10,10,0,1,0"
    cur[0] = (0, 120, 120)  # your cursor on the page: drawn in, a small patch
    r.run(0.3, dt=0.01)
    h = b.frames[-1][0].split(",")
    assert int(h[4]) <= 12 and int(h[5]) <= 19
    r.buddy.stop_show()
    r.run(0.1)
    assert page.closed and b.lines[-1] == "Zt0"


def test_private_pages_are_blacked_out(tmp=None):
    from claude_voice.deskbrowser import TabShow

    page = FakeTab()
    page.frame[:] = 200
    page.url, page.title = "https://netbanking.example/login", "Log in"
    img = TabShow(page).picture()
    assert img.mean() < 10  # black, but for the words "private page"


def test_cursor_on_its_screens(tmp=None):
    r = Rig()
    cur = [None]
    r.buddy.cursor = lambda: cur[0]
    r.run(0.3)
    cur[0] = (1, 30, 40)
    r.run(0.1)
    cur[0] = (0, 200, 10)
    r.run(0.1)
    cur[0] = None
    r.run(0.1)
    hs = [l for l in r.sent if l.startswith("H")]
    assert hs == ["H1,30,40", "H0,200,10", "H-"]


class SpeedBoard(FakeBoard):
    """A board whose USB chip only keeps up to `top` baud."""

    def __init__(self, name, top):
        super().__init__(name)
        self.top, self.baud, self.asked = top, 115200, None

    def set_baud(self, b):
        self.baud = b
        return True

    def write(self, data):
        if self.asked and self.baud != self.asked:
            return  # wrong speed: garbage
        if self.baud > self.top:
            return
        for line in data.decode("latin-1").split("\n"):
            if line.startswith("U"):
                self.asked = int(line[1:])
                self.out += b"u\r\n"
                return
        super().write(data)

    def read(self):
        if self.baud > self.top or (self.asked and self.baud != self.asked):
            self.asked = None if self.baud == 115200 else self.asked  # (it went back to 115200 by itself)
            return b""
        return super().read()


def test_cable_goes_as_fast_as_it_can(tmp=None):
    boards = []

    def open_port(name):
        boards.append(SpeedBoard(name, 1000000))
        return boards[-1]

    r = Rig()
    r.buddy.open_port = open_port
    r.run(0.3)
    assert r.buddy.linked and boards[-1].baud == 1000000 and r.buddy.slow["COM10"] == {2000000}


def test_your_voice_widens_its_eyes(tmp=None):
    r = Rig()
    r.run(0.3)
    r.s["you"] = 0.5
    r.run(0.5)
    vs = [l for l in r.sent if l.startswith("V")]
    assert vs and set(vs) == {"V4"} and len(vs) <= 4  # a few times a second, not every pass
    r.s["you"] = None
    r.run(0.2)
    assert r.sent.count("V0") == 1
    r.run(1)
    assert r.sent.count("V0") == 1
