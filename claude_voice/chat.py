"""Written conversation: the chat window's history (chat.json) and the channel a typed message is answered through.

    you type -> Assistant.written() -> handle() with a ChatChannel -> her replies are written, not spoken
    she has something to say on her own -> Assistant._out() -> into the history, spoken only in voice mode

The history is kept on this PC: the last 300 messages in chat.json; when it fills up, the oldest 100 move to
chat_archive/<year-month>.jsonl (one message per line), so nothing is thrown away. Nothing in it is sent anywhere by itself: Claude gets the
conversation it's in, as before, and a few recent lines when a written conversation starts again.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime
from pathlib import Path

from .identity import SECRET

log = logging.getLogger(__name__)
_KEEP = 300  # in chat.json; past this, the oldest go to the archive until _AFTER are left
_AFTER = 200


class ChatLog:
    def __init__(self, path: Path, on_change=None) -> None:
        self.path, self.on_change = path, on_change
        self._lock = threading.Lock()
        try:
            got = json.loads(path.read_text(encoding="utf-8"))
            self.items = [m for m in got if isinstance(m, dict) and m.get("text")] if isinstance(got, list) else []
        except (OSError, ValueError):
            self.items = []
        self.unread = 0
        self.live = ""  # her reply while she's still writing it; shown, never saved
        self.total = len(self.items)  # messages added since it started, counting the ones loaded: only ever grows
        self.archive = path.parent / "chat_archive"

    def writing(self, text: str) -> None:
        """Her reply so far, so the window can show it as it's written."""
        self.live = str(text)
        if self.on_change:
            self.on_change({"kind": "live"})

    def add(self, who: str, text: str, kind: str = "reply") -> dict:
        """who: "you" or "her". kind: reply, note (unasked), question (needs a yes or no), glance."""
        m = {"at": datetime.now().isoformat(timespec="seconds"), "who": who, "text": str(text).strip()[:4000], "kind": kind}
        with self._lock:
            if who == "her":
                self.live = ""
            self.items.append(m)
            self.total += 1
            if len(self.items) > _KEEP:
                self._archive()
            if who == "her" and kind != "reply":
                self.unread += 1
            try:
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(self.items, ensure_ascii=False, indent=0), encoding="utf-8")
                tmp.replace(self.path)
            except OSError:
                log.exception("Could not save chat.json")
        if self.on_change:
            self.on_change(m)
        return m

    def _archive(self) -> None:
        """Move the oldest messages to chat_archive/<year-month>.jsonl, leaving _AFTER. Kept if the archive can't be written."""
        old = self.items[:-_AFTER]
        try:
            self.archive.mkdir(exist_ok=True)
            months: dict[str, list[dict]] = {}
            for m in old:
                months.setdefault(str(m.get("at", ""))[:7] or "undated", []).append(m)
            for month, ms in months.items():
                with open(self.archive / f"{month}.jsonl", "a", encoding="utf-8") as f:  # nothing secret kept for good
                    f.writelines(json.dumps({**m, "text": "(left out: looked like a password or code)"}
                                            if SECRET.search(m["text"]) else m, ensure_ascii=False) + "\n" for m in ms)
        except OSError:
            log.exception("Could not archive old chat messages; keeping them in chat.json")
            self.items = self.items[-_KEEP * 3:]  # don't grow without end
            return
        self.items = self.items[-_AFTER:]
        log.info("Moved %d old chat messages to %s", len(old), self.archive.name)

    def since(self, seen: int) -> tuple[list[dict], int, bool]:
        """For a window that has shown `seen` messages (by total): (what's new, the total now, redraw from scratch?).
        Counts by total, not by length: once the history is full its length stops changing."""
        with self._lock:
            new = self.total - seen
            if new < 0 or new > len(self.items):
                return list(self.items), self.total, True
            return self.items[len(self.items) - new:], self.total, False

    def recent(self, n: int = 6, hours: float = 12) -> list[dict]:
        cut = datetime.now().timestamp() - hours * 3600
        with self._lock:
            return [m for m in self.items[-n:] if datetime.fromisoformat(m["at"]).timestamp() > cut]

    def context(self) -> str:
        """When a written conversation starts again: the last few lines, so it can pick up where you left off."""
        lines = [f"{'User' if m['who'] == 'you' else 'You'}: {m['text'][:200]}" for m in self.recent()
                 if m["kind"] != "question" and not SECRET.search(m["text"])]
        return "\n[Earlier in your written chat:\n" + "\n".join(lines) + "]" if lines else ""


class ChatChannel:
    """Where a typed message's answer goes: written into the chat, and questions get Yes and No buttons."""

    def __init__(self, log_: ChatLog, ask_ui=None, seconds: float = 180) -> None:
        self.log, self.ask_ui, self.seconds = log_, ask_ui, seconds
        self._answer: list[bool] = []
        self._answered = threading.Event()
        self.said: list[str] = []

    def say(self, text: str) -> None:
        if text and text.strip():
            self.said.append(text)
            self.log.add("her", text, "reply")

    def confirm(self, question: str) -> bool:
        """Only for what really needs the user's yes; anything but a click on Yes in time means no."""
        self._answered.clear()
        if self.ask_ui:  # the buttons first, then the line that makes the window show them
            self.ask_ui(question, self.answer)
        self.log.add("her", question, "question")
        ok = self._answered.wait(self.seconds)
        yes = ok and bool(self._answer and self._answer[-1])
        self.log.add("you", "Yes" if yes else "No" if ok else "(no answer)", "reply")
        return yes

    def answer(self, yes: bool) -> None:
        self._answer.append(yes)
        self._answered.set()
