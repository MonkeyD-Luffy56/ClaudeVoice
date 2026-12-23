"""Tasks, reminders and projects the two of you are keeping track of, in plans.json.

Claude proposes changes in its replies ("tasks"); this file checks and stores them. Reminders are spoken
by the app itself when they're due, so they work without asking Claude.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path

from .identity import SECRET

log = logging.getLogger(__name__)


def when(text) -> datetime | None:
    """An ISO date or date and time; a date alone means 9 in the morning."""
    try:
        text = str(text or "").strip()
        got = datetime.fromisoformat(text)
        return got.replace(tzinfo=None, hour=9) if len(text) <= 10 else got.replace(tzinfo=None)
    except ValueError:
        return None


class Planner:
    def __init__(self, path: Path) -> None:
        self.path, self._lock = path, threading.RLock()
        self.items: list[dict] = []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.items = [i for i in data if isinstance(i, dict) and i.get("text")]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            log.exception("plans.json could not be read; keeping it as plans.bad.json")
            try:
                path.replace(path.with_suffix(".bad.json"))
            except OSError:
                pass

    def _save(self) -> None:
        done = [i for i in self.items if i.get("done")][-30:]
        self.items = [i for i in self.items if not i.get("done") or i in done]
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def open(self) -> list[dict]:
        return [i for i in self.items if not i.get("done")]

    def _find(self, match: str) -> dict | None:
        """The open task with exactly this text, or else the first whose text contains it or is part of it."""
        match = " ".join(match.split()).lower()
        if not match:
            return None
        exact = next((i for i in self.open() if i["text"].lower() == match), None)
        return exact or next((i for i in self.open() if match in i["text"].lower() or i["text"].lower() in match), None)

    def apply(self, changes) -> int:
        """[{"op": add/done/drop/progress, "text" or "match", "due", "project", "note"}]"""
        if not isinstance(changes, list):
            return 0
        made = 0
        with self._lock:
            now = datetime.now().isoformat(timespec="minutes")
            for c in changes[:6]:
                if not isinstance(c, dict):
                    continue
                op = str(c.get("op") or "add").lower()
                text = " ".join(str(c.get("text") or "").split())[:160]
                note = " ".join(str(c.get("note") or "").split())[:200]
                item = self._find(str(c.get("match") or text))
                if SECRET.search(text) or SECRET.search(note):
                    continue
                due = when(c.get("due"))
                if op == "add" and text and len(self.open()) < 60:
                    if item is None or item["text"].lower() != text.lower():
                        item = {"text": text, "since": now, "project": bool(c.get("project"))}
                        self.items.append(item)
                    if due:
                        item["due"] = due.isoformat(timespec="minutes")
                        item.pop("reminded", None)
                elif item is not None and op == "done":
                    item["done"] = now
                elif item is not None and op == "drop":
                    self.items.remove(item)
                elif item is not None and op == "progress" and (note or due):
                    if note:
                        item["note"], item["updated"] = note, now
                    if due:
                        item["due"] = due.isoformat(timespec="minutes")
                        item.pop("reminded", None)
                else:
                    continue
                made += 1
                log.info("Plans: %s %s", op, text or item["text"])
            if made:
                self._save()
        return made

    def due(self) -> dict | None:
        now = datetime.now()
        return next((i for i in self.open() if not i.get("reminded") and (d := when(i.get("due"))) and d <= now), None)

    def reminded(self, item: dict) -> None:
        with self._lock:
            item["reminded"] = datetime.now().isoformat(timespec="minutes")
            self._save()

    @staticmethod
    def reminder(item: dict) -> str:
        late = datetime.now() - when(item["due"])
        text = item["text"].rstrip(".")
        if late > timedelta(minutes=20):
            return f"This was due {_spoken(when(item['due']))}, while I wasn't able to tell you: {text}."
        return f"Reminder: {text}."

    def brief(self) -> str:
        """What's on today, for the first hello of the day; "" if there's nothing worth saying."""
        today = datetime.now().date()
        soon = [i for i in self.open() if (d := when(i.get("due"))) and d.date() <= today]
        if not soon:
            return ""
        names = [i["text"].rstrip(".") for i in soon[:3]]
        more = f", and {len(soon) - 3} more" if len(soon) > 3 else ""
        return "On today's list: " + "; ".join(names) + more + "."

    def prompt(self) -> str:
        lines = []
        for i in self.open()[-30:]:
            lines.append(f"- {'Project: ' if i.get('project') else ''}{i['text']}"
                         + (f" (due {i['due'].replace('T', ' ')})" if i.get("due") else "")
                         + (f" (progress {i['updated'][:10]}: {i['note']})" if i.get("note") else ""))
        done = [f"- {i['text']} ({i['done'][:10]})" for i in self.items if i.get("done")][-5:]
        return "\n\n# Tasks and projects you're keeping track of\n" + ("\n".join(lines) or "(none)") \
            + ("\nRecently finished:\n" + "\n".join(done) if done else "")


def _spoken(d: datetime) -> str:
    day = {0: "today", 1: "yesterday"}.get((datetime.now().date() - d.date()).days, f"on {d:%d %B}".replace(" 0", " "))
    return f"{day} at {d:%I:%M %p}".replace(" 0", " ")
