"""When the Claude plan is used up, the app waits instead of trying over and over."""
from datetime import datetime

from claude_voice import brain


def test_reads_when_the_limit_ends(tmp):
    now = datetime(2026, 12, 20, 5, 55)
    assert brain.limit_ends("You've hit your 5-hour limit · resets 6:20am (Asia/Kolkata)", now) == datetime(2026, 12, 20, 6, 21)
    assert brain.limit_ends("resets 12am", datetime(2026, 12, 20, 22, 0)) == datetime(2026, 12, 21, 0, 1)
    assert brain.limit_ends("no time given", now) == datetime(2026, 12, 20, 6, 55)
    assert brain.limit_ends("resets 5:50am", now) == datetime(2026, 12, 20, 6, 5)  # just over: look again soon


def test_one_try_then_wait_then_back(tmp):
    b, tries = object.__new__(brain.Brain), []
    import threading
    b._lock, b.idle_reset, b._turns, b.max_turns, b.memory, b.on_reply = threading.Lock(), 0, 0, 40, None, lambda r: None
    b.size, b._last_ask = 0, 0.0
    b._alive, b._stop, b._start = lambda: True, lambda: None, lambda: None

    def used_up(*a):
        tries.append(1)
        raise brain.BrainError("You've hit your 5-hour limit")

    b._exchange = used_up
    try:
        b.ask("hi")
        raise AssertionError("no error")
    except brain.LimitError:
        pass
    assert len(tries) == 1 and brain.limited()
    b._exchange = lambda *a: '{"say": "hi"}'
    b.ask("hi")  # what the user asks for is still tried
    assert not brain.limited()
