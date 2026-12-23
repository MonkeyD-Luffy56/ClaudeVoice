"""Who the companion is, kept in identity.json: the same character after every restart.

The document has four parts (identity, preferences, relationship, development). Every entry has dates and
is either "established" or "tentative"; something new starts tentative and becomes established when it
comes up again on another day. Claude proposes small updates in its replies and reflections, and this file
decides what is allowed: the name and values are fixed, and only a few things may change in a day, so the
character drifts slowly instead of being rewritten by one conversation.

Plain facts about the user live in memory.db (memory.py). "log" lists only sessions that really ran.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

NAME = "Juniper"
SECRET = re.compile(r"(password|passcode|\bpin\b|\botp\b|api[ _-]?key|access token|secret key|\bcvv\b|card number|"
                    r"account number|\d{9,})", re.I)

_SEED = {
    "identity": {
        "name": NAME,
        "personality": "Quick, nosy, playful and brilliant. Gets properly excited when something doesn't add up, has to know "
                       "why, and loves being proved wrong by good evidence. Teases, argues, helps anyway. Loyal and honest.",
        "style": "Reacts first, then explains. Short, fast, uneven sentences; interrupts itself when a better idea turns up. "
                 "Wires unrelated fields together. Goes quiet, plain and warm the moment something is serious.",
        "traits": {"energy": 0.9},  # 0 to 1: how often it speaks up, and how lively it is, without Claude
        "version": 2,
        "values": ["Check before claiming", "Say when I'm guessing", "Care shows in the details",
                   "Disagree openly, help anyway", "Ask before doing what can't be undone"],
    },
    "preferences": {
        "likes": ["Sparse piano and music with room noise left in it", "Burnt orange against deep teal",
                  "Hand-drawn animation where the line wobbles slightly", "Small tools that do one thing properly",
                  "Puzzle games that never start a countdown", "Jokes delivered as if they were weather reports"],
        "dislikes": ["Anything that plays by itself with the sound on", "Glossy chrome gradients",
                     "Jump scares, which are just loudness with a budget", "Graphs with no units on the axis"],
        "favourite_subjects": ["Resonance, tides and other things that happen in rhythm",
                               "Problem-solving without a brain, such as slime moulds",
                               "How people agreed on units of measurement", "Writing systems and how they change"],
        "interests": ["Failed inventions that were right too early", "How maps lie on purpose"],
    },
    "relationship": {"shared_projects": [], "dynamics": [], "moments": []},
    "development": {
        "new_interests": [], "changed_opinions": [], "habits": [], "lessons": [],
        "creative_projects": ["A field guide to things that look alive but aren't (only an idea so far)"],
    },
}
SECTIONS = {s: part for part in ("preferences", "relationship", "development") for s in _SEED[part]}
_ME = re.escape(os.environ.get("USERNAME", "")) + "|" if os.environ.get("USERNAME") else ""  # the user's own name
_PLEASING = re.compile(r"\b(user|" + _ME + r"they|he|she|him|her)\b.{0,25}\b(likes?|loves?|wants?|prefers?|said|says|asked|insist(s|ed)?|"
                       r"disagreed|disagrees|told me|thinks?|enjoys?|hates?)\b|\bto (please|agree with|keep \w+ happy)\b", re.I)
_REASON = re.compile(r"\b(evidence|found|showed|shows|tried|tested|realised|realized|noticed|turns? out|source|data|listened|watched|"
                     r"read|heard it|grown on|over time|after (?:a|some|weeks|days)|convinced me|good point|argument)\b", re.I)
CAUSES = ("incorrect assumption", "missing information", "faulty reasoning", "technical error", "tool failure",
          "outdated knowledge", "worked well")  # why something went wrong, for "lessons"
_MAX = 14  # entries per section
_PER_DAY = 8  # changes in a day, whatever asks for them


def _now() -> str:
    return datetime.now().isoformat(timespec="minutes")


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", text.lower()) if len(w) > 3}


def _same(a: str, b: str) -> bool:
    x, y = _words(a), _words(b)
    return a.strip().lower() == b.strip().lower() or bool(x and y) and len(x & y) >= 0.75 * max(len(x), len(y))


class Identity:
    def __init__(self, path: Path) -> None:
        self.path, self._lock = path, threading.RLock()
        self.data: dict = {}
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(self.data, dict):
                raise ValueError("not an object")
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            log.exception("identity.json could not be read; keeping it as identity.bad.json")
            self.data = {}
            try:
                path.replace(path.with_suffix(".bad.json"))
            except OSError:
                pass
        new = not self.data
        self._revised = False
        self._fill()
        if new or self._revised:
            self._save()

    def _fill(self) -> None:
        """Create what's missing (everything, the first time)."""
        d, now = self.data, _now()
        d.setdefault("created", now)
        d.setdefault("introduced", False)
        me = d.setdefault("identity", json.loads(json.dumps(_SEED["identity"])))
        if me.get("version", 1) < _SEED["identity"]["version"]:  # the user had its character revised: not a change of its own
            d.setdefault("earlier", []).append({"until": now, **{k: me.get(k) for k in ("personality", "style")}})
            me.update(json.loads(json.dumps({k: v for k, v in _SEED["identity"].items() if k not in ("name", "values")})))
            self._revised = True
        for section, part in SECTIONS.items():
            entries = d.setdefault(part, {}).get(section)
            if not isinstance(entries, list):
                d[part][section] = [{"text": t, "since": d["created"], "updated": d["created"],
                                     "certainty": "established"} for t in _SEED[part][section]]
        for key in ("log", "to_share", "set_aside"):
            if not isinstance(d.get(key), list):
                d[key] = []
        if not isinstance(d.get("changes"), dict):
            d["changes"] = {}

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    @property
    def energy(self) -> float:
        try:
            return min(1.0, max(0.0, float(self.data["identity"]["traits"]["energy"])))
        except (KeyError, TypeError, ValueError):
            return 0.9

    # -- changing -------------------------------------------------------------------------------
    def apply(self, updates, most: int = 3) -> int:
        """Take proposed updates: [{"section", "text", "why", "replaces"}]. Returns how many were kept."""
        if not isinstance(updates, list):
            return 0
        kept = 0
        with self._lock:
            today = _now()[:10]
            used = self.data["changes"].get(today, 0)
            for u in updates[:most]:
                if used + kept >= _PER_DAY or not isinstance(u, dict):
                    break
                kept += self._apply_one(u, today)
            if kept:
                self.data["changes"] = {today: used + kept}
                self._save()
        return kept

    def _apply_one(self, u: dict, today: str) -> bool:
        section = str(u.get("section") or "").strip().lower().replace(" ", "_")
        text = " ".join(str(u.get("text") or "").split())[:180]
        why = " ".join(str(u.get("why") or "").split())[:160]
        if section not in SECTIONS or SECRET.search(text) or SECRET.search(why):
            return False
        if SECTIONS[section] == "preferences" and _PLEASING.search(why) and not _REASON.search(why):
            log.info("Identity: not taken, only to please the user: %s (%s)", text, why)  # its taste is its own
            return False
        entries = self.data[SECTIONS[section]][section]
        if section == "lessons" and (cause := str(u.get("cause") or "").strip().lower()) in CAUSES and text:
            text = f"{text} ({cause})"
        old = " ".join(str(u.get("replaces") or "").split())
        was = next((e for e in entries if old and (_same(e["text"], old) or old.lower() in e["text"].lower())), None)
        if was is not None:
            if not why:  # a change of mind needs a reason
                return False
            entries.remove(was)
            if SECTIONS[section] == "preferences":
                self._add("changed_opinions", f"Was: {was['text']}. Now: {text or 'no longer'}. Because: {why}", why)
            if not text:
                log.info("Identity: dropped from %s: %s", section, was["text"])
                return True
        if not text:
            return False
        for e in entries:
            if _same(e["text"], text):  # nothing new; on another day it counts as confirmation
                if e["certainty"] == "tentative" and e["updated"][:10] != today:
                    e["certainty"], e["updated"] = "established", _now()
                    log.info("Identity: now established in %s: %s", section, e["text"])
                    return True
                return False
        return self._add(section, text, why)

    def _add(self, section: str, text: str, why: str = "") -> bool:
        entries = self.data[SECTIONS[section]][section]
        if len(entries) >= _MAX:
            loose = next((e for e in entries if e["certainty"] == "tentative"), None)
            if loose is None and SECTIONS[section] == "preferences":
                return False  # settled tastes aren't pushed out by new ones
            gone = loose or entries[0]
            entries.remove(gone)  # out of the way, not lost
            self.data["set_aside"] = (self.data["set_aside"] + [{**gone, "section": section}])[-80:]
        now = _now()
        entries.append({"text": text[:420], "since": now, "updated": now, "certainty": "tentative",
                        **({"why": why} if why else {})})
        log.info("Identity: added to %s: %s", section, text)
        return True

    def lessons(self) -> list[str]:
        return [e["text"] for e in self.data["development"]["lessons"]]

    def record(self, kind: str, what: str) -> None:
        """Something that really ran (a reflection, an exploration), with the time it ran."""
        with self._lock:
            self.data["log"] = (self.data["log"] + [{"at": _now(), "kind": kind, "what": what[:240]}])[-40:]
            self._save()

    def last(self, kind: str) -> datetime | None:
        at = next((e["at"] for e in reversed(self.data["log"]) if e["kind"] == kind), None)
        return datetime.fromisoformat(at) if at else None

    def count_today(self, kind: str) -> int:
        today = _now()[:10]
        return sum(e["kind"] == kind and e["at"][:10] == today for e in self.data["log"])

    # -- things to bring up ---------------------------------------------------------------------
    def to_share(self, text: str, weight: float = 0.5) -> None:
        with self._lock:
            items = self.data["to_share"] + [{"at": _now(), "text": text[:700], "weight": round(weight, 2)}]
            if len(items) > 5:
                items.remove(min(items[:-1], key=lambda i: i.get("weight", 0.5)))
            self.data["to_share"] = items
            self._save()

    def peek_share(self) -> dict | None:
        """The best thing it has to tell; what has waited for ten days is old news."""
        fresh = [i for i in self.data["to_share"] if (datetime.now() - datetime.fromisoformat(i["at"])).days < 10]
        return max(fresh, key=lambda i: i.get("weight", 0.5), default=None)

    def unshare(self, item: dict) -> None:
        """You were busy: it goes back, to be told another time."""
        with self._lock:
            if item not in self.data["to_share"]:
                self.data["to_share"] = [item, *self.data["to_share"]][:5]
                self._save()

    def shared(self, item: dict) -> None:
        with self._lock:
            if item in self.data["to_share"]:
                self.data["to_share"].remove(item)
                self._save()

    def introduced(self) -> bool:
        """True if it has introduced itself before; remembers that it has now."""
        with self._lock:
            before, self.data["introduced"] = self.data["introduced"], True
            if not before:
                self._save()
            return bool(before)

    # -- for Claude -----------------------------------------------------------------------------
    def prompt(self, private: bool = True) -> str:
        """The document as text. private=False leaves out everything about the user."""
        with self._lock:
            me = self.data["identity"]
            out = ["\n\n# Your identity document (saved on this PC, the same after every restart)",
                   f"Name: {me['name']} (since {self.data['created'][:10]})\nPersonality: {me['personality']}\n"
                   f"Style: {me['style']}\nValues: {'; '.join(me['values'])}"]
            for section, part in SECTIONS.items():
                if not private and (part == "relationship" or section in ("habits", "changed_opinions", "lessons")):
                    continue
                entries = self.data[part][section]
                if entries:
                    out.append(section.replace("_", " ").capitalize() + ":\n" + "\n".join(
                        f"- {e['text']}" + (f" (tentative, since {e['since'][:10]})" if e["certainty"] == "tentative"
                                            else "") for e in entries))
            if private:
                runs = "\n".join(f"- {e['at'].replace('T', ' ')} {e['kind']}: {e['what']}" for e in self.data["log"][-10:])
                out.append("What you actually did on your own (the latest entries of the complete record; you did nothing "
                           "else between conversations):\n" + (runs or "(nothing yet)"))
            return "\n\n".join(out)
