"""Her own window (browsing.py, presence.py, Studio.watch), without Chrome, YouTube or Claude: a fake browser and a
fake Claude run stand in. The real window was tried on the PC separately."""

import json
from datetime import date, timedelta

from claude_voice import browsing as B, config, presence as PR, routine, studio as ST
from claude_voice.brain import Memory
from claude_voice.expressions import Library
from claude_voice.identity import Identity


class Clock:
    def __init__(self):
        self.t, self.idle, self.locked = 1000.0, 0.0, False

    def tick(self, seconds, idle=None):
        self.t += seconds
        self.idle = self.idle + seconds if idle is None else idle


def watch_presence(c):
    return PR.Presence(idle=lambda: c.idle, is_locked=lambda: c.locked, clock=lambda: c.t)


def test_presence_needs_time_both_ways(tmp):
    c = Clock()
    p = watch_presence(c)
    assert p.update() == PR.ACTIVE
    c.tick(30, idle=30)
    assert p.update() == PR.ACTIVE  # 30 s without input isn't idle yet
    c.tick(40, idle=70)
    assert p.update() == PR.IDLE
    c.tick(240, idle=310)
    first = p.update()
    c.tick(15, idle=325)
    assert p.update() == PR.AWAY and first != PR.AWAY  # away only once it's been seen twice, apart
    c.tick(1, idle=0)
    assert p.update() == PR.RETURNING and not p.away()
    c.tick(60, idle=200)
    assert p.update() == PR.RETURNING  # back is held a while: one key press doesn't flip it back and forth
    c.tick(70, idle=0)
    assert p.update() == PR.ACTIVE and p.here()


def test_a_locked_pc_is_away(tmp):
    c = Clock()
    p = watch_presence(c)
    p.update()
    c.locked = True
    c.tick(1, idle=1)
    p.update()
    c.tick(11, idle=12)
    assert p.update() == PR.AWAY


def test_saved_keeps_the_session_and_starts_each_day_afresh(tmp):
    path = tmp / "her_window.json"
    s = B.Saved(path)
    s.minutes, s.queue, s.seen = 12.5, ["tides", "", "moss"], ["a1"]
    s.session = {"id": "x", "stage": "pages"}
    s.save()
    again = B.Saved(path)
    assert again.minutes == 12.5 and again.queue == ["tides", "moss"] and again.session["stage"] == "pages"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["day"] = (date.today() - timedelta(days=1)).isoformat()
    path.write_text(json.dumps(data), encoding="utf-8")
    yesterday = B.Saved(path)
    assert yesterday.minutes == 0 and yesterday.session == {"id": "x", "stage": "pages"} and yesterday.seen == ["a1"]
    path.write_text("not json", encoding="utf-8")
    assert B.Saved(path).session is None


class FakeBrowser:
    """Stands in for her Chrome: what a session asks of it, and nothing on the screen."""
    stop_at = None  # "watch": raise Stopped there
    made = 0

    def __init__(self, presence, stop=lambda: False, paused=lambda: False, keeper=None):
        self.stop, self.keeper = stop, None
        FakeBrowser.made += 1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def find_videos(self, query):
        return [{"id": "seen1", "title": "Old", "channel": "c", "seconds": 300},
                {"id": "long1", "title": "Too long", "channel": "c", "seconds": 7200},
                {"id": "vid1", "title": "Slime moulds", "channel": "Lab", "seconds": 240}]

    def details(self, vid):
        return {"title": "Slime moulds", "channel": "Lab", "seconds": 240, "description": "d", "transcript": ["hello", "moulds"]}

    def watch(self, start, most, progress):
        if FakeBrowser.stop_at == "watch":
            raise B.Stopped("stopped" if self.stop() else "paused")
        progress(start + 30, 30.0, b"\xff\xd8 not really a jpeg")
        progress(start + 60, 60.0)
        return {"position": start + 60, "watched": 60.0, "why": "the end"}

    def find_pages(self, query, most=2):
        return ["https://example.org/a", "https://example.org/b", "https://example.org/c"]

    def read(self, url, seconds=25):
        if url.endswith("/b"):
            raise TimeoutError("didn't load")
        return {"url": url, "title": "Page " + url[-1], "text": "slime " * 100}


def make(tmp):
    """A Studio set up for her window, with everything it would touch kept in tmp."""
    saved = (config.ROOT, config.WORKSHOP, config.SETTINGS_FILE, B.STATE, B.FOLDER, B.Browser,
             ST.full_screen, ST._plenty, routine.quiet_now)
    config.ROOT, config.WORKSHOP, config.SETTINGS_FILE = tmp, tmp / "workshop", tmp / "settings.json"
    B.STATE, B.FOLDER, B.Browser = tmp / "her_window.json", tmp / "workshop" / ".window", FakeBrowser
    ST.full_screen, ST._plenty, routine.quiet_now = (lambda skip=(): False), (lambda: True), (lambda: False)
    FakeBrowser.stop_at, FakeBrowser.made = None, 0
    s = ST.Studio(Identity(tmp / "identity.json"), Library(tmp / "e.json"), Memory(tmp / "m.json"))
    s.started -= 3600
    calls = []

    def run(prompt, message, *rest, images=None, **kw):
        calls.append({"prompt": prompt, "message": message, "images": images or []})
        return {"title": "Slime that learns", "note": "Moulds remember where food was.", "kind": "research",
                "next_watch": "physarum maze", "share": ""}

    s._run = run
    return s, calls, lambda: (s.memory.db.close(), setattr(config, "ROOT", saved[0]), setattr(config, "WORKSHOP", saved[1]),
                              setattr(config, "SETTINGS_FILE", saved[2]), setattr(B, "STATE", saved[3]),
                              setattr(B, "FOLDER", saved[4]), setattr(B, "Browser", saved[5]),
                              setattr(ST, "full_screen", saved[6]), setattr(ST, "_plenty", saved[7]),
                              setattr(routine, "quiet_now", saved[8]))


def test_a_session_watches_reads_and_writes_it_down_honestly(tmp):
    s, calls, undo = make(tmp)
    try:
        saved = B.Saved()
        saved.seen = ["seen1"]
        saved.save()
        assert s.watch()
        assert len(calls) == 1 and FakeBrowser.made == 1  # one Claude run for the whole session
        msg = calls[0]["message"]
        assert "You watched 1:00 of it, muted" in msg and "moulds" in msg and "you read: “Page a”, https://example.org/a" in msg
        assert "Page b" not in msg  # the page that didn't load isn't claimed
        notes = list((tmp / "workshop").rglob("*.md"))
        text = "\n".join(n.read_text(encoding="utf-8") for n in notes)
        assert "*In my window: watched “Slime moulds” (Lab), 1:00 of 4:00, with its transcript; read 2 pages.*" in text
        assert "https://www.youtube.com/watch?v=vid1" in text and "https://example.org/a" in text and "example.org/b" not in text
        after = B.Saved()
        assert after.session is None and after.queue == ["physarum maze"] and "vid1" in after.seen and after.minutes == 1.0
        assert s.identity.count_today("watching") == 1
    finally:
        undo()


def test_stop_ends_it_and_pause_keeps_it_for_later(tmp):
    s, calls, undo = make(tmp)
    try:
        saved = B.Saved()
        saved.seen = ["seen1"]
        saved.save()
        FakeBrowser.stop_at = "watch"
        s.watch()  # paused in the middle (not stopped): kept
        kept = B.Saved().session
        assert kept and kept["stage"] == "video" and kept["video"]["id"] == "vid1" and not calls
        FakeBrowser.stop_at = None
        assert s.identity.count_today("watching") == 0  # a paused session doesn't use up one of the day's
        assert not s._watch_due()  # not straight away: ten minutes after a pause
        since = s._since
        s._since = lambda kind: timedelta(minutes=11) if kind == "watching (paused)" else since(kind)
        assert s._watch_due()  # then it goes on with it, before anything else
        s._since = since
        s.watch()
        assert len(calls) == 1 and B.Saved().session is None and "vid1" in B.Saved().seen
        assert B.Saved().seen.count("vid1") == 1  # the same video, not a second session

        saved = B.Saved()
        saved.seen = []  # something new to watch
        saved.save()
        FakeBrowser.stop_at = "watch"
        s._window_stop.set = lambda: None
        s._window_stop.is_set = lambda: True  # you pressed stop
        s.watch()
        assert B.Saved().session is None and len(calls) == 1 and not B.FOLDER.exists()
    finally:
        undo()


def test_when_a_session_is_due(tmp):
    s, calls, undo = make(tmp)
    try:
        assert s._watch_due()
        config.save_setting("window_paused", True)
        assert not s._watch_due()
        config.save_setting("window_paused", False)
        config.save_setting("her_window", False)
        assert not s._watch_due()
        config.save_setting("her_window", True)
        ST.full_screen = lambda skip=(): True  # a game or a presentation in front
        assert not s._watch_due()
        ST.full_screen = lambda skip=(): False
        routine.quiet_now = lambda: True
        s.presence.update = lambda: PR.ACTIVE
        assert not s._watch_due()  # quiet hours while you're here
        s.presence.update = lambda: PR.AWAY
        assert s._watch_due()  # but not while you're away
        routine.quiet_now = lambda: False
        saved = B.Saved()
        saved.minutes = 119
        saved.save()
        assert not s._watch_due()  # today's minutes are used up (120 by default now)
        saved.session = {"id": "x", "stage": "pages"}
        saved.save()
        assert s._watch_due()  # except to finish the one under way
        saved.minutes, saved.session = 0, None
        saved.save()
        s.watch()
        s.presence.update = lambda: PR.ACTIVE
        assert not s._watch_due()  # not straight after one while you're using the PC
        gap = s._gap
        assert timedelta(minutes=15) <= gap <= timedelta(minutes=30)
        assert all(not s._watch_due() for _ in range(5)) and s._gap == gap  # the random wait holds until the next session
        s.presence.update = lambda: PR.AWAY
        assert s._watch_due()  # you're away: no waiting
    finally:
        undo()


def test_images_go_to_claude_in_the_message(tmp):
    from claude_voice import claude_run

    seen = {}

    class Done:
        returncode = 0

        def __init__(self, cmd, **kw):
            seen["cmd"], seen["kw"] = cmd, kw

        def communicate(self, data=None, timeout=None):
            seen["input"] = data
            line = json.dumps({"type": "result", "result": "{\"ok\": 1}", "usage": {}, "is_error": False})
            return (line + "\n", "")

        def poll(self):
            return 0

        def kill(self):
            pass

    old = claude_run.subprocess.Popen, claude_run.shutil.which, config.WORKSHOP
    claude_run.subprocess.Popen, claude_run.shutil.which, config.WORKSHOP = Done, (lambda name: "claude"), tmp
    try:
        try:
            claude_run.run("system", "what is this?", tmp, images=[b"\xff\xd8abc"])
        except Exception:
            pass  # only what was sent is checked here
    finally:
        claude_run.subprocess.Popen, claude_run.shutil.which, config.WORKSHOP = old
    cmd = " ".join(seen.get("cmd") or [])
    assert "--input-format stream-json" in cmd
    sent = seen["input"] if isinstance(seen["input"], str) else seen["input"].decode()
    message = json.loads(sent.strip().splitlines()[0])
    blocks = message["message"]["content"]
    assert blocks[0]["type"] == "image" and blocks[0]["source"]["data"] == "/9hhYmM=" and blocks[-1]["text"] == "what is this?"


def test_you_can_take_her_window(tmp):
    see = B.see_through
    assert see(False, True, True, True, True) == (0, False)  # hidden stays hidden, even if it's yours
    assert see(True, True, False, False, False) == (45, False)  # your pointer over it: see-through, clicks pass
    assert see(True, True, True, False, False) == (255, True)  # tap Alt: solid
    assert see(True, True, False, False, True) == (255, True)  # and it stays solid while your pointer is on it
    assert see(True, False, False, False, True) == (255, False)  # pointer gone: back to normal
    assert see(True, True, False, True, False) == (255, False)  # yours: never fades

    class FakeKeeper:
        open, handed = True, False

        def hand(self, on):
            self.handed = on

    s, calls, undo = make(tmp)
    try:
        assert "Nothing's open" in s.window("yours", True)
        s.kind, s._keeper = "watching", FakeKeeper()
        assert "yours" in s.window("yours", True).lower() and s._keeper.handed
        assert "Back to my video" in s.window("yours", False) and not s._keeper.handed
        s._keeper.open = False
        assert "Nothing's open" in s.window("yours", True)
    finally:
        s.kind = ""
        undo()
