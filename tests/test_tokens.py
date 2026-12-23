"""What is sent to Claude: only what it hasn't had yet, and nothing while the plan is used up."""
import json
import threading
import types

from datetime import datetime

from claude_voice import config, persona, usage
from claude_voice.brain import LimitError

try:
    import cv2
    import numpy as np

    from claude_voice import main
except ImportError:  # in the container for maintenance sessions, which has no packages for the screen and the keyboard
    main = None


def _assistant():
    a = object.__new__(main.Assistant)
    a.brain = types.SimpleNamespace(conversation=1, prepare=lambda: None)
    a._sent = {}
    return a


def _screens(shade):
    im = np.full((1080, 1920, 3), 30, np.uint8)
    cv2.rectangle(im, (200, 200), (900, 700), (shade,) * 3, -1)
    return lambda max_width=1280, quality=70: (main.SHOT_SCALE.__setitem__(0, 1920 / max_width), cv2.imencode(
        ".jpg", cv2.resize(im, (max_width, max_width * 9 // 16)))[1].tobytes())[1]


def test_the_same_screen_is_sent_once(tmp):
    if main is None:
        return
    a, old = _assistant(), main.screenshot_jpeg
    try:
        main.screenshot_jpeg = _screens(200)
        assert a._picture(1600)
        assert a._picture(1152) is None and main.SHOT_SCALE[0] == 1920 / 1600  # clicks still fit the picture Claude has
        assert a._picture(1600, always=True)
        main.screenshot_jpeg = _screens(90)
        assert a._picture(1152) and a._picture(1600) and a._picture(1600) is None  # sharper when it was only glanced at
        a.brain.conversation = 2
        assert a._picture(1600)  # a new conversation hasn't seen anything
    finally:
        main.screenshot_jpeg = old


def test_only_new_text_is_sent(tmp):
    if main is None:
        return
    a = _assistant()
    text = ["one line\ntwo lines"]
    a.screen = types.SimpleNamespace(screen_text=lambda limit: text[0])
    assert "one line" in a._screen_text()
    assert "one line" not in a._screen_text()
    text[0] = "one line\nsomething new"
    out = a._screen_text()
    assert "something new" in out and "one line" not in out and "1 more lines" in out


def test_usage_is_counted_without_content(tmp):
    old, config.USAGE_FILE = config.USAGE_FILE, tmp / "usage.json"
    try:
        n = usage.count({"input_tokens": 2, "cache_creation_input_tokens": 10, "cache_read_input_tokens": 100, "output_tokens": 5}, "talking")
        assert n == 112 and usage.count(None, "talking") == 0 and usage.count({}, "talking") == 0
        day = next(iter(json.loads(config.USAGE_FILE.read_text()).values()))
        assert day["talking: new"] == 12 and day["talking: written"] == 5 and all(isinstance(v, int) for v in day.values())
        assert "conversation (before categories)" in usage.today()
        usage.count({"input_tokens": 3, "cache_read_input_tokens": 50, "output_tokens": 7}, usage.SCREEN, 2.5, True)
        with usage.working_on(usage.REFLECTION):
            assert usage.current() == usage.REFLECTION
        assert usage.current() == usage.OTHER
        t = usage.totals(7)
        assert t[usage.SCREEN] == {"times": 1, "new": 3, "re-read": 50, "written": 7, "seconds": 2.5, "pictures": 1}
        text = usage.report()
        assert "Today:" in text and "Last 7 days:" in text and "screen observations: 1 calls" in text and "with a picture" in text
    finally:
        config.USAGE_FILE = old


def test_unanswered_question_is_answered_once_later(tmp):
    if main is None:
        return
    a = _assistant()
    asked, spoken = [], []
    a._busy, a._unasked, a._said_alone = threading.Lock(), False, ""
    a._waiting = (("10:00", "why is the sky blue", None),)

    def used_up(*k, **q):
        raise LimitError(datetime(2026, 1, 1, 6, 20))

    a.brain.ask = used_up
    a._catch_up()
    assert len(a._waiting) == 1
    a.brain.ask = lambda *k, **q: asked.append(k) or '{"mood": "happy", "say": "Scattering!"}'
    a._speak_up = lambda say, mood: False  # you were talking
    a._catch_up()
    a._speak_up = lambda say, mood: spoken.append(say) or True
    a._catch_up()
    assert len(asked) == 1 and spoken == ["Scattering!"] and not a._waiting and not a._busy.locked()
    assert "6:20" in persona.offline(LimitError(datetime(2026, 1, 1, 6, 20)).back, True)
