"""JuniperAI's window (hub.py) and what it relies on, without opening a window: her brain settings, her own app/perch
actions, pictures for tkinter, and the usage numbers the window shows."""

import types
from pathlib import Path

import numpy as np

from claude_voice import config, hub, usage

try:
    from claude_voice import actions as A, main as M
except ImportError:  # no pynput where her own changes are tested
    A = M = None


def test_brain_defaults_to_opus_low(tmp):
    assert config.MODEL in config.MODELS and config.EFFORT in config.EFFORTS
    assert "claude-opus-5-5" in config.MODELS and "low" in config.EFFORTS


def test_app_and_perch_go_to_the_window_handler(tmp):
    if A is None:
        return
    acts = A.Actions.__new__(A.Actions)
    seen = []
    acts.ui = lambda a: seen.append(a) or "ok"
    assert acts._run({"type": "app", "page": "room"}) == "ok"
    assert acts._run({"type": "perch", "title": "Chrome"}) == "ok"
    assert [s["type"] for s in seen] == ["app", "perch"]


def _her(ran, asked, logged, events):
    import threading
    return types.SimpleNamespace(
        _MOVES=M.Assistant._MOVES, _NOT_UNASKED=M.Assistant._NOT_UNASKED, _hands_free=M.Assistant._hands_free, _busy=threading.Lock(), events=lambda *e: events.append(e),
        actions=types.SimpleNamespace(run_all=lambda xs: ran.extend(xs) or ["ok"], new_request=lambda q="": asked.append(q)),
        identity=types.SimpleNamespace(record=lambda kind, what: logged.append((kind, what))))


def test_what_she_does_unasked(tmp):
    if M is None:
        return
    reply = {"actions": [{"type": "keys", "keys": "k"}, {"type": "app", "page": "room"}, {"type": "click", "x": 1, "y": 2},
                         {"type": "perch", "title": "Edge"}]}
    saved = (M.config.setting, M.idle_seconds, M._cursor)
    try:
        M._cursor = lambda: (5, 5)
        for free, idle, busy, want, present in (
                (False, 60, False, ["app", "perch"], None),  # switched off: only moving herself
                (True, 1, False, ["keys", "app", "click", "perch"], True),  # you're at the PC: her own pointer only
                (True, 60, True, ["app", "perch"], None),  # she's busy with something you asked
                (True, 60, False, ["keys", "app", "click", "perch"], False)):  # you're away
            M.config.setting = lambda name, default=None, free=free: free if name == "free_hands" else default
            M.idle_seconds = lambda idle=idle: idle
            ran, asked, logged, events = [], [], [], []
            her = _her(ran, asked, logged, events)
            if busy:
                her._busy.acquire()
            M.Assistant._own_moves(her, dict(reply, actions=reply["actions"] + [{"type": "recycle", "path": "x"}]))
            assert [r["type"] for r in ran] == want, (free, idle, busy, ran)  # never deleting things on her own
            if present is not None:  # with nothing asked (the strictest rules), written down, the lock given back
                assert asked == [""] and her.actions.own and her.actions.present == present
                assert logged and logged[0][0] == "did on her own" and not her._busy.locked()
                assert events[0] == ("acting", "own") and events[-1] == ("idle",)
            else:
                assert not asked and not logged
        # you take the mouse: she stops
        M.config.setting = lambda name, default=None: True if name == "free_hands" else default
        M.idle_seconds = lambda: 60  # (away: moving the mouse means you're back)
        spots = iter([(0, 0), (0, 0), (0, 0), (400, 300), (400, 300)])
        M._cursor = lambda: next(spots, (400, 300))
        ran = []
        her = _her(ran, [], [], [])
        M.Assistant._own_moves(her, reply)
        assert [r["type"] for r in ran] == ["keys"] and not her._busy.locked()  # moved after the first one
    finally:
        M.config.setting, M.idle_seconds, M._cursor = saved


def test_pictures_keep_her_see_through_edges(tmp):
    img = np.zeros((4, 4, 4), np.uint8)
    img[1:3, 1:3] = (0, 0, 200, 255)  # premultiplied red, opaque
    out = hub.composite(img, hub.CARD)
    assert tuple(out[0, 0]) == tuple(int(hub.CARD[i:i + 2], 16) for i in (5, 3, 1))  # background shows through
    assert tuple(out[1, 1]) == (0, 0, 200)


def test_usage_page_reads_the_recorded_numbers(tmp):
    was = config.USAGE_FILE
    try:
        config.USAGE_FILE = Path(tmp) / "usage.json"
        usage.count({"input_tokens": 1000, "cache_read_input_tokens": 9000, "output_tokens": 50}, usage.SPOKEN, 2.0, True)
        usage.count({"input_tokens": 10, "cache_read_input_tokens": 90, "output_tokens": 5}, usage.SCREEN, 1.0)
        t = usage.totals(1)
        assert t[usage.SPOKEN]["times"] == 1 and t[usage.SPOKEN]["new"] == 1000 and t[usage.SPOKEN]["pictures"] == 1
        assert sum(v["times"] for v in t.values()) == 2
    finally:
        config.USAGE_FILE = was
