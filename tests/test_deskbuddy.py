"""The desk mascot link (deskbuddy.py), with a pretend board: no real port is opened."""

import ctypes

from claude_voice import deskbuddy as db


class FakeBoard:
    """A port whose board answers J? like the DeskMascot sketch (or doesn't, if it runs another sketch)."""

    def __init__(self, name, mascot=True, fail_after=None):
        self.name, self.mascot, self.fail_after = name, mascot, fail_after
        self.lines, self.out, self.closed = [], b"", False
        self.buf, self.pixels, self.frames, self.ack = b"", 0, [], True

    def write(self, data):
        if self.fail_after is not None and len(self.lines) >= self.fail_after:
            raise OSError(31, "write failed")
        self.buf += data
        while self.buf:
            if self.pixels:  # a frame's pixels, like the sketch's zRead
                take = min(self.pixels, len(self.buf))
                self.frames[-1][1] += self.buf[:take]
                self.buf, self.pixels = self.buf[take:], self.pixels - take
                if not self.pixels and self.ack:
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
            if line.startswith("Z") and line != "Ze":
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


def test_juniper_visits_across_both_screens(tmp=None):
    from claude_voice.deskshow import GAP, SCREEN, VisitShow

    r = Rig()
    r.run(0.3)
    v = VisitShow(state=lambda: {"astate": "speaking", "emotion": "happy"}, side=-1, linger=1.0)
    r.buddy.play(v)
    r.run(25, dt=0.05)
    frames = r.boards[-1].frames
    assert r.buddy.show is None and r.ended == [v] and v.exit_side == 1
    masks = [int(h[1:].split(",")[0]) for h, _ in frames]
    xs = [int(h[1:].split(",")[1]) for h, _ in frames]
    assert masks[0] == 1 and 3 in masks and masks[-1] == 2  # in on the left, across both, out on the right
    assert xs == sorted(xs)  # left to right all the way
    steps = [b - a for a, b in zip(xs, xs[1:])]
    assert max(steps) <= 11  # small steps: her blank edges wipe where she was
    assert all(len(px) == 78 * 57 * 2 for _, px in frames)


def test_visit_can_be_cut_short(tmp=None):
    from claude_voice.deskshow import VisitShow

    r = Rig()
    r.run(0.3)
    v = VisitShow(side=1, linger=30)
    r.buddy.play(v)
    r.run(4, dt=0.05)  # walking in from the right
    r.buddy.leave()
    r.run(6, dt=0.05)
    assert r.buddy.show is None and v.exit_side == 1  # out the way she came, well before 30 s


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
