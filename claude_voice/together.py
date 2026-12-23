"""What the two of you share: topics that keep coming back, running jokes, and what you talked about last.

Kept in together.json on this PC. Claude only labels a conversation's topic (a few words, in its reply) and names a running
joke when one forms or gets called back; counting, choosing and remembering happen here. Nothing secret is kept.

    reply "topic" -> topics[label] = days it came up -> recurring: on 3 or more days in the last 30
    reply "joke"  -> jokes[text]   = first, last, times -> the ones that came back are "running"
"""

from __future__ import annotations

import json
import logging
import random
import threading
from datetime import datetime, timedelta
from pathlib import Path

from .identity import SECRET, _same

log = logging.getLogger(__name__)
_TOPICS, _JOKES, _DAYS = 80, 20, 30


def _day() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _label(text, most: int = 60) -> str:
    text = " ".join(str(text or "").split()).strip(" .")[:most]
    return "" if not text or SECRET.search(text) else text


class Together:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}
        if not isinstance(self.data, dict):
            self.data = {}
        for key in ("topics", "jokes"):
            self.data[key] = self.data.get(key) if isinstance(self.data.get(key), type({} if key == "topics" else [])) else ({} if key == "topics" else [])
        self.data.setdefault("last", {})

    def _save(self) -> None:
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            log.exception("Could not save together.json")

    # -- from replies ------------------------------------------------------------------------------
    def take(self, reply: dict) -> None:
        """A reply to something you said: its topic label and running joke, if it gave them."""
        topic, joke = _label(reply.get("topic"), 40).lower(), _label(reply.get("joke"), 120)
        if not topic and not joke:
            return
        with self._lock:
            if topic:
                same = next((t for t in self.data["topics"] if _same(t, topic) or t == topic), topic)
                days = self.data["topics"].setdefault(same, [])
                if _day() not in days:
                    days.append(_day())
                    del days[:-12]
                self.data["last"] = {"topic": same, "at": datetime.now().isoformat(timespec="minutes")}
                if len(self.data["topics"]) > _TOPICS:  # forget the ones that came up least recently
                    for old in sorted(self.data["topics"], key=lambda t: self.data["topics"][t][-1])[:len(self.data["topics"]) - _TOPICS]:
                        del self.data["topics"][old]
            if joke:
                was = next((j for j in self.data["jokes"] if _same(j["text"], joke)), None)
                if was is None:
                    self.data["jokes"] = (self.data["jokes"] + [{"text": joke, "first": _day(), "last": _day(), "times": 1}])[-_JOKES:]
                elif was["last"] != _day():
                    was["last"], was["times"] = _day(), was["times"] + 1
            self._save()

    # -- reading ---------------------------------------------------------------------------------
    def recurring(self, most: int = 5) -> list[str]:
        cut = (datetime.now() - timedelta(days=_DAYS)).strftime("%Y-%m-%d")
        with self._lock:
            counted = {t: len([d for d in days if d >= cut]) for t, days in self.data["topics"].items()}
        return sorted((t for t, n in counted.items() if n >= 3), key=lambda t: -counted[t])[:most]

    def running(self, most: int = 3) -> list[str]:
        with self._lock:
            back = sorted((j for j in self.data["jokes"] if j["times"] >= 2), key=lambda j: (-j["times"], j["last"]))
        return [j["text"] for j in back[:most]]

    def last_time(self) -> str:
        """"the Godzilla show (yesterday)", or "" when it was today or there's nothing."""
        last = self.data.get("last") or {}
        try:
            days = (datetime.now().date() - datetime.fromisoformat(last["at"]).date()).days
        except (KeyError, TypeError, ValueError):
            return ""
        if days < 1:
            return ""
        return f"{last['topic']} ({'yesterday' if days == 1 else f'{days} days ago'})"

    def context(self) -> str:
        """For the first message of a conversation: a few words, or ""."""
        parts = []
        if last := self.last_time():
            parts.append(f"last time you two talked about {last}")
        if topics := self.recurring():
            parts.append("keeps coming up between you: " + ", ".join(topics))
        if jokes := self.running():
            parts.append("running jokes: " + "; ".join(jokes))
        return f"\n[Between you two: {'. '.join(parts)}. Call back to these only when it fits naturally.]" if parts else ""

    def callback(self) -> str:
        """Something shared to bring up when it wants to talk: a running joke or a recurring topic, or ""."""
        options = [f"your running joke: {j}" for j in self.running()] + [f"something that keeps coming up with the user: {t}" for t in self.recurring(3)]
        return random.choice(options) if options else ""

    def page(self) -> str:
        out = ["# What we share\n"]
        if last := self.last_time():
            out.append(f"Last time: {last}\n")
        out += ["## Keeps coming up\n", *(f"- {t}" for t in self.recurring(10))] if self.recurring(10) else ["Nothing recurring yet.\n"]
        if jokes := self.running(10):
            out += ["\n## Running jokes\n", *(f"- {j}" for j in jokes)]
        return "\n".join(out) + "\n"
