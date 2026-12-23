"""The companion's decision loop: look around, decide whether anything is worth doing, do it, remember it.

    observe -> is something worth doing? -> no: stay idle
                                         -> yes: is it allowed now? -> do it -> write down what really happened

Looking and choosing happen on this PC and cost nothing. Only a conversation starter, a reflection and an
exploration ask Claude, and each has a daily limit. Sharing something and asking your opinion are local.
There are no fixed quiet hours unless you set some: late at night it only speaks up when you're clearly at the PC.
Meetings, presentations, games, Windows' Do not disturb, "be quiet" and the menu settings hold it back; reminders
you asked for, and reports on work you asked for, aren't held back by them.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

from . import config

log = logging.getLogger(__name__)


@dataclass
class State:
    """What it can tell about the moment, all of it local."""
    hour: int = 12
    clear: bool = True  # nobody is in the middle of saying something
    free: bool = True  # and you two aren't in a conversation
    here: bool = True  # you're at the PC
    watching: bool = False  # or a video is on, so you may be there without touching anything
    meeting: bool = False
    presenting: bool = False  # others can see the screen: nothing is said or shown until it's over
    engrossed: bool = False  # a game or a video is in front
    quiet: bool = False  # quiet hours you set, or Windows' Do not disturb
    ask: bool = False  # it has a question of its own to ask your opinion on
    starts: bool = True  # it may start conversations
    reminder: bool = False  # something is due
    report: bool = False  # work you asked for is finished
    waiting: bool = False  # a question from when the Claude plan was used up can be answered now
    brief: bool = False  # today's list hasn't been mentioned yet, and has something on it
    share: bool = False  # it has something to tell
    since_share: float = 1e9  # seconds
    share_gap: float = 1800  # how long it leaves between two of those (curiosity.py)
    deep: bool = False  # you're typing away at something
    serious: bool = False  # something sad or worrying is going on
    since_talk: float = 1e9
    since_start: float = 1e9
    starts_today: int = 0
    own_time: str = ""  # the reflection or exploration that's due


def choose(s: State) -> str:
    """The one thing worth doing now; "" = stay idle. In order: reminders, results of work you asked for, today's
    list, conversation, its own projects. Your requests and running tasks come before all of it (free, clear)."""
    present = s.here or s.watching
    if s.presenting:
        return ""
    if s.reminder and s.meeting:
        return "silent reminder"
    if s.reminder and present and s.clear:
        return "reminder"
    if not (s.free and s.clear):
        return ""
    if s.report and present and not s.meeting:
        return "report"
    if s.waiting and present and not s.meeting:
        return "catch up"
    if s.starts and s.here and not (s.quiet or s.meeting or s.engrossed):
        if s.brief and 5 <= s.hour < 15:
            return "brief"
        if s.deep and s.share and not s.serious and s.since_share > s.share_gap and s.since_talk > 600:
            return "note"  # you're busy typing: it leaves it in the chat instead of saying it
        if s.deep or s.serious:
            return s.own_time
        if s.share and s.since_share > s.share_gap and s.since_talk > 300:
            return "share"
        night = s.hour >= 23 or s.hour < 6  # fine if you're up, but less of it
        if s.ask and s.since_share > s.share_gap * (2 if night else 1) and s.since_talk > (2400 if night else 1200):
            return "ask"
        if not night and s.starts_today < config.STARTS_PER_DAY and s.since_talk > 2700 and s.since_start > 5400:
            return "start"
    return s.own_time


_DOING = {"video": "watching a video", "music": "listening to music", "code": "coding", "terminal": "working in a terminal",
          "chat": "chatting", "reading": "reading a document", "browsing": "browsing", "game": "playing a game"}


class Day:
    """What you've been doing lately, as kinds and minutes. Kept in memory only, without titles or contents."""

    def __init__(self) -> None:
        self.past: list[tuple[str, float]] = []  # (what, seconds), oldest first
        self.now, self.since, self._new, self._new_at, self._seen = "", 0.0, "", 0.0, 0.0

    def look(self, kind: str, here: bool, t: float) -> str:
        """Note what's on. Returns the new thing when you've really switched to it (2 minutes), else ""."""
        what = _DOING.get(kind, "") if here else ""
        gap, self._seen = t - self._seen, t
        if gap > 600:  # the PC slept
            self.now, self._new = "", ""
        if what != self._new:
            self._new, self._new_at = what, t
        if self._new == self.now or t - self._new_at < 120:
            return ""
        if self.now:
            self.past = (self.past + [(self.now, self._new_at - self.since)])[-5:]
        self.now, self.since = self._new, self._new_at
        return self.now

    def line(self, t: float) -> str:
        """For Claude: "coding for 80 min; before that watching a video (40 min)"."""
        if not self.now or t - self.since < 600:
            return ""
        before = [f"{w} ({round(s / 60)} min)" for w, s in self.past[-2:] if s > 300]
        return f"\n[The user has been {self.now} for about {round((t - self.since) / 60)} min" \
            + (f"; before that {', '.join(reversed(before))}" if before else "") + "]"


def quiet_now(hour: int | None = None) -> bool:
    """Is it quiet hours? The setting is [from, to] in whole hours, or null for none."""
    span = config.setting("quiet_hours", config.QUIET_HOURS)
    try:
        start, end = (int(h) % 24 for h in span)
    except (TypeError, ValueError):
        return False
    hour = datetime.now().hour if hour is None else hour
    return start <= hour < end if start <= end else hour >= start or hour < end


@dataclass
class Routine:
    """Runs choose() every few seconds. observe() gives the State, doers maps its answers to functions."""
    observe: object
    doers: dict
    every: float = 10.0
    _stop: threading.Event = field(default_factory=threading.Event)
    _soon: threading.Event = field(default_factory=threading.Event)

    def poke(self) -> None:
        """Something changed: look now rather than at the next turn."""
        self._soon.set()

    def start(self) -> None:
        threading.Thread(target=self._loop, name="routine", daemon=True).start()

    def close(self) -> None:
        self._stop.set()
        self._soon.set()

    def step(self) -> str:
        what = choose(self.observe())
        if what:
            began = time.monotonic()
            log.info("Decided on: %s", what)
            self.doers[what]()
            log.info("Finished: %s (%.0f s)", what, time.monotonic() - began)
        return what

    def _loop(self) -> None:
        while True:
            self._soon.wait(self.every)
            self._soon.clear()
            if self._stop.is_set():
                return
            try:
                self.step()
            except Exception:
                log.exception("Decision loop failed")
                self._stop.wait(60)
