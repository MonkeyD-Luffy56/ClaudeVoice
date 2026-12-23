"""How the companion feels and what it has grown fond of, kept in heart.json.

This is a model of a character's feelings, not a claim that software feels anything. Each feeling has a strength
that fades by itself at its own pace (surprise in minutes, attachment over months), several can be there at once,
and they carry over restarts. Nothing runs in the background: strengths are worked out when somebody asks.

What it feels inside is separate from the "mood" of a reply, which is only how that reply sounds. The inner state
nudges what it does in its room and is mentioned to Claude in one short line when it has changed.

Jealousy and loneliness stay faint on purpose: they may colour a joke, never pressure anyone.
"""

from __future__ import annotations

import json
import logging
import random
import threading
import time
from datetime import date, datetime
from pathlib import Path

from .identity import SECRET, _same
from .memory import _words

log = logging.getLogger(__name__)

# feeling: (minutes until it has halved, the strongest it can get, what it weakens)
FEELINGS: dict[str, tuple[float, float, tuple[str, ...]]] = {
    "happiness": (90, 1.0, ("sadness", "disappointment")), "excitement": (25, 1.0, ("boredom",)),
    "curiosity": (120, 1.0, ("boredom",)), "amusement": (15, 1.0, ("frustration",)),
    "affection": (360, 0.9, ("loneliness",)), "comfort": (180, 0.9, ("nervousness", "loneliness")),
    "pride": (150, 0.9, ("disappointment",)), "satisfaction": (120, 0.9, ("frustration",)),
    "frustration": (40, 0.8, ("comfort",)), "disappointment": (120, 0.8, ("excitement",)),
    "sadness": (180, 0.8, ("amusement",)), "loneliness": (60, 0.3, ()), "boredom": (30, 0.7, ()),
    "confusion": (12, 0.9, ()), "surprise": (4, 1.0, ("boredom",)), "nervousness": (30, 0.7, ("comfort",)),
    "concern": (90, 0.9, ("amusement",)), "jealousy": (15, 0.3, ()), "anticipation": (240, 0.9, ("boredom",)),
    "nostalgia": (60, 0.8, ()), "attachment": (60 * 24 * 45, 1.0, ("loneliness",)),
}
_REST = {"curiosity": 0.35, "comfort": 0.2}  # its temperament: where it settles when nothing happens
# How a reply sounds leaves a small trace inside.
_FROM_MOOD = {"happy": "happiness", "excited": "excitement", "playful": "amusement", "amused": "amusement",
              "calm": "comfort", "sad": "sadness", "sympathetic": "concern", "serious": "concern", "surprised": "surprise",
              "annoyed": "frustration", "nervous": "nervousness", "proud": "pride", "curious": "curiosity",
              "confused": "confusion", "analysing": "curiosity"}
# What each feeling makes likelier while it's by itself: things to do (app.py) and pieces of its room.
_LEANS: dict[str, dict[str, float]] = {
    "happiness": {"hum": 1, "bounce": 1, "walk": .5, "balloon": 1}, "excitement": {"bounce": 2, "spin": 1.5, "kite": 1},
    "curiosity": {"lookaround": 1, "shelf": 1.5, "globe": 2, "telescope": 2, "window": .5, "camera": 1},
    "amusement": {"yoyo": 1.5, "bubbles": 1, "cricket": 1}, "affection": {"hum": 1, "plant": .5},
    "comfort": {"chai": 1, "sit": 1, "chair": 1}, "pride": {"celebrate": 1.5, "shelf": .5},
    "satisfaction": {"chai": 1.5, "stretch": 1, "chair": 1}, "frustration": {"tap": 2, "exercise": 2, "walk": 1},
    "disappointment": {"sigh": 2, "sit": 1, "window": 1}, "sadness": {"umbrella": 2, "sigh": 1.5, "window": 2, "sit": 1},
    "loneliness": {"window": 1, "guitar": 1.5}, "boredom": {"lie": 2, "sigh": 1, "yoyo": 1.5, "plane": 1.5},
    "confusion": {"lookaround": 1.5}, "nervousness": {"tap": 1.5, "lookaround": 1, "plant": 1},
    "concern": {"sit": .5, "plant": 1}, "anticipation": {"walk": 1, "tap": .5, "window": 1},
    "nostalgia": {"daydream": 2, "guitar": 1.5, "window": 1.5, "shelf": 1},
}
_LIFT = {"excitement": .25, "happiness": .15, "anticipation": .15, "curiosity": .1, "amusement": .1, "pride": .1, "satisfaction": .05}
_DRAG = {"sadness": .3, "loneliness": .2, "concern": .2, "disappointment": .2, "boredom": .15, "frustration": .1, "nervousness": .1}
# the colour of a day: picked once a day, nudged by how it feels; it changes how it plays and talks, not what's true
TEMPERS = {"chatty": {"hum": 1.5, "express": 1.5}, "focused": {"tap": 1.4, "lookaround": 1.3, "spin": .6, "kite": .6},
           "dreamy": {"daydream": 1.8, "lie": 1.5, "window": 1.5, "plane": 1.3}, "mischievous": {"peekaboo": 1.8, "chase": 1.6, "spin": 1.4, "bounce": 1.3},
           "contemplative": {"sit": 1.5, "chai": 1.4, "shelf": 1.4, "daydream": 1.3}}
_TEMPER_FROM = {"amusement": "mischievous", "excitement": "chatty", "happiness": "chatty", "boredom": "dreamy", "nostalgia": "dreamy",
                "sadness": "contemplative", "concern": "contemplative", "curiosity": "focused", "frustration": "focused"}
KINDS = ("object", "place", "subject", "book", "project", "activity", "conversation", "creation", "routine", "person")
_MOST, _PER_DAY = 16, 2  # treasured things, and new ones in a day
_SAVE_EVERY = 30.0  # seconds, for changes that aren't worth a write of their own


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _clean(text, most: int) -> str:
    text = " ".join(str(text or "").split())[:most]
    return "" if SECRET.search(text) else text


def _strength(v: float) -> str:
    return "faint" if v < 0.3 else "mild" if v < 0.5 else "clear" if v < 0.75 else "strong"


class Heart:
    def __init__(self, path: Path) -> None:
        self.path, self._lock = path, threading.RLock()
        self.data: dict = {}
        self._saved, self._dirty, self._shown = time.monotonic(), False, ""
        self._recalled: dict[str, float] = {}  # what it was reminded of, and when
        self._stirred = time.monotonic()  # when something last happened; only time spent running counts
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(self.data, dict):
                raise ValueError("not an object")
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            log.exception("heart.json could not be read; keeping it as heart.bad.json")
            self.data = {}
            try:
                path.replace(path.with_suffix(".bad.json"))
            except OSError:
                pass
        for key, kind in (("feelings", dict), ("treasures", list), ("put_away", list), ("history", list), ("places", dict), ("months", dict)):
            if not isinstance(self.data.get(key), kind):
                self.data[key] = kind()
        good = {}
        for name, f in self.data["feelings"].items():
            try:
                good[name] = {"level": float(f["level"]), "at": datetime.fromisoformat(f["at"]).isoformat(),
                              "why": str(f.get("why") or "")}
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
        self.data["feelings"] = {n: f for n, f in good.items() if n in FEELINGS}
        self.data["treasures"] = [t for t in self.data["treasures"] if isinstance(t, dict) and t.get("what")]

    # -- saving ----------------------------------------------------------------------------------
    def save(self, now: bool = False) -> None:
        """Write it down if something changed (small changes wait up to half a minute; now=True doesn't)."""
        with self._lock:
            if not self._dirty or not now and time.monotonic() - self._saved < _SAVE_EVERY:
                return
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
            self._dirty, self._saved = False, time.monotonic()

    # -- feeling ---------------------------------------------------------------------------------
    def _level(self, name: str) -> float:
        f, rest = self.data["feelings"].get(name), _REST.get(name, 0.0)
        if f is None:
            return rest
        minutes = max(0.0, (datetime.now() - datetime.fromisoformat(f["at"])).total_seconds() / 60)
        return rest + (f["level"] - rest) * 0.5 ** (minutes / FEELINGS[name][0])

    def level(self, name: str) -> float:
        with self._lock:
            return self._level(name)

    def feel(self, name: str, strength: float = 0.3, why: str = "") -> bool:
        """Something happened that moves it. Strength adds up, with less effect the stronger it already is."""
        name = str(name or "").strip().lower()
        if name not in FEELINGS:
            return False
        try:
            strength = min(0.6, max(0.0, float(strength)))
        except (TypeError, ValueError):
            strength = 0.25
        if not strength > 0:  # zero, or not a number at all
            return False
        why = _clean(why, 140)
        with self._lock:
            _, most, weakens = FEELINGS[name]
            before = self._level(name)
            level = min(most, before + strength * (1 - before))
            self._set(name, level, why)
            for other in weakens:
                if (was := self._level(other)) > _REST.get(other, 0.0) + 0.02:
                    self._set(other, was * (1 - 0.5 * strength), None)
            if strength >= 0.1:
                months = self.data["months"]
                month = months.setdefault(_now()[:7], {})
                month[name] = int(month.get(name, 0)) + 1
                for old in sorted(months)[:-12]:
                    del months[old]
            if before < 0.6 <= level and why:  # strong enough to look back on
                self.data["history"] = (self.data["history"] + [{"at": _now(), "feeling": name, "why": why}])[-40:]
            self._stirred, self._dirty = time.monotonic(), True
        return True

    def recall(self, text: str) -> str:
        """What you say may remind it of a moment it felt strongly: a little of that feeling comes back."""
        words = set(_words(text))
        with self._lock:
            for h in reversed(self.data["history"]):
                why = str(h.get("why") or "")
                shared = words & set(_words(why))
                if len(shared) < 2 or h.get("feeling") not in FEELINGS or h["at"][:10] == _now()[:10] \
                        or time.monotonic() - self._recalled.get(why, -1e9) < 6 * 3600:
                    continue
                self._recalled[why] = time.monotonic()
                self.feel(h["feeling"], 0.08)
                return f"\n[This touches a moment you remember, {h['at'][:10]}, {h['feeling']}: {why}]"
        return ""

    def _set(self, name: str, level: float, why: str | None) -> None:
        old = self.data["feelings"].get(name, {})
        self.data["feelings"][name] = {"level": round(level, 3), "at": _now(),
                                       "why": old.get("why", "") if not why else why}

    def from_mood(self, mood: str) -> None:
        """The way it just spoke leaves a small trace."""
        if name := _FROM_MOOD.get(str(mood or "").lower()):
            self.feel(name, 0.12)

    def take(self, reply: dict, share: float = 1.0, source: str = "with you") -> None:
        """The "feel" and "treasure" parts of a reply: at most one feeling and one thing, checked here."""
        feel = reply.get("feel")
        feel = feel[0] if isinstance(feel, list) and feel else feel
        if isinstance(feel, dict):
            try:
                strength = min(0.5, float(feel.get("strength", 0.25))) * share
            except (TypeError, ValueError):
                strength = 0.25 * share
            self.feel(feel.get("feeling"), strength, feel.get("why"))
        if isinstance(thing := reply.get("treasure"), dict):
            if thing.get("let_go"):
                self.let_go(thing["let_go"])
            else:
                self.treasure(thing.get("what"), thing.get("kind"), thing.get("why"), source)

    def now(self, least: float = 0.2) -> list[tuple[str, float, str]]:
        """The feelings there at the moment, strongest first: (name, strength, why)."""
        with self._lock:
            levels = {n: self._level(n) for n in {*self.data["feelings"], *_REST} if n != "attachment"}
            still = (time.monotonic() - self._stirred) / 3600  # hours in which nothing happened
            levels["boredom"] = max(levels.get("boredom", 0.0), min(0.5, (still - 0.3) * 0.4))
            levels["loneliness"] = max(levels.get("loneliness", 0.0), min(0.3, (still - 3) * 0.1))
            found = [(n, v, self.data["feelings"].get(n, {}).get("why", "") if v > _REST.get(n, 0) + 0.05 else "")
                     for n, v in levels.items() if v >= least]
        return sorted(found, key=lambda f: -f[1])

    # -- things it's fond of ---------------------------------------------------------------------
    def treasure(self, what, kind="", why="", source: str = "with you") -> bool:
        """Grow fond of something, or fonder: coming back to it on another day strengthens it."""
        what, why, kind = _clean(what, 120), _clean(why, 180), str(kind or "").strip().lower()
        if not what or kind not in KINDS:
            return False
        with self._lock:
            today = _now()[:10]
            for t in self.data["treasures"]:
                if _same(t["what"], what):
                    if t["last"][:10] == today:
                        return False
                    t.update(last=_now(), times=t["times"] + 1)
                    self._dirty = True
                    self.feel("attachment", 0.1, f"came back to {what}")
                    return True
            if not why or sum(t["since"][:10] == today for t in self.data["treasures"] + self.data["put_away"]) >= _PER_DAY:
                return False  # it has to mean something, and not everything can
            if len(self.data["treasures"]) >= _MOST:  # the one that meant least lately is put away, not thrown out
                least = min(self.data["treasures"], key=lambda t: (t["times"], t["last"]))
                self.data["treasures"].remove(least)
                self.data["put_away"] = (self.data["put_away"] + [least])[-60:]
            self.data["treasures"].append({"what": what, "kind": kind, "why": why, "since": _now(), "last": _now(),
                                           "times": 1, "source": source})
            self.feel("attachment", 0.15, f"{what}: {why}")
            self._dirty = True
        log.info("Fond of something new (%s): %s", kind, what)
        self.save(now=True)
        return True

    def let_go(self, what) -> bool:
        what = str(what or "").strip()
        with self._lock:
            found = next((t for t in self.data["treasures"] if what and (
                _same(t["what"], what) or len(what) > 3 and what.lower() in t["what"].lower())), None)
            if found is None:
                return False
            self.data["treasures"].remove(found)
            self.data["put_away"] = (self.data["put_away"] + [found])[-60:]
            self._dirty = True
        self.save(now=True)
        return True

    def forget(self, words: str) -> None:
        """You asked it to forget something: that goes for what it felt about it too."""
        w = str(words).lower().strip()
        if len(w) < 2:
            return
        with self._lock:
            for key in ("treasures", "put_away", "history"):
                self.data[key] = [e for e in self.data[key] if w not in json.dumps(e, ensure_ascii=False).lower()]
            for f in self.data["feelings"].values():
                if w in f["why"].lower():
                    f["why"] = ""
            self._dirty = True
        self.save(now=True)

    def went(self, piece: str) -> None:
        """It spent a while at a piece of its furniture: favourites come from what it really does."""
        with self._lock:
            self.data["places"][piece] = int(self.data["places"].get(piece, 0)) + 1
            self._dirty = True

    # -- what it does with them ------------------------------------------------------------------
    def energy(self, trait: float = 0.9, hour: int | None = None) -> float:
        """How lively it is now, 0.2 to 1.2: its character, the day (some days are just slower), the hour and its feelings."""
        hour = datetime.now().hour if hour is None else hour
        daily = random.Random(f"energy {date.today()}").uniform(0.75, 1.15)
        clock = 0.45 if 1 <= hour < 6 else 0.7 if hour >= 23 or hour < 1 else 0.85 if hour < 9 else 1.0
        feel = sum((_LIFT.get(n, 0) - _DRAG.get(n, 0)) * v for n, v, _ in self.now())
        return round(min(1.2, max(0.2, trait * daily * clock + feel)), 2)

    def temper(self) -> str:
        """Today's mood colour, chosen the first time it's asked for each day and kept."""
        today = str(date.today())
        with self._lock:
            got = self.data.get("today")
            if isinstance(got, dict) and got.get("day") == today and got.get("temper") in TEMPERS:
                return got["temper"]
            weights = {t: 1.0 for t in TEMPERS}
            for name, level, _ in self.now():
                if name in _TEMPER_FROM:
                    weights[_TEMPER_FROM[name]] += 2 * level
            pick = random.Random(f"temper {today}").choices(list(weights), list(weights.values()))[0]
            self.data["today"] = {"day": today, "temper": pick}
            self._dirty = True
            return pick

    def today(self, trait: float = 0.9) -> str:
        e = self.energy(trait)
        word = "low-key and slow" if e < 0.5 else "steady" if e < 0.8 else "lively" if e < 1.0 else "buzzing"
        return f"{word}, in a {self.temper()} mood"

    def leaning(self) -> dict[str, float]:
        """How much likelier its feelings and today's mood make each activity and piece of furniture (1 = as usual)."""
        out: dict[str, float] = dict(TEMPERS[self.temper()])
        for name, level, _ in self.now():
            for act, pull in _LEANS.get(name, {}).items():
                out[act] = out.get(act, 1.0) + pull * level
        with self._lock:
            for t in self.data["treasures"]:
                if t["kind"] in ("place", "object", "activity"):
                    for act in {a for lean in _LEANS.values() for a in lean}:
                        if act in t["what"].lower().split():
                            out[act] = out.get(act, 1.0) + 0.6
        return {act: min(3.0, w) for act, w in out.items()}

    # -- for Claude ------------------------------------------------------------------------------
    def line(self) -> str:
        """One line about the moment, only when it differs from the last one given."""
        feelings = [(n, _strength(v), why) for n, v, why in self.now()[:3]]
        key = "; ".join(f"{n} {s}" for n, s, _ in feelings)
        if not feelings or key == self._shown:
            return ""
        self._shown = key
        return "\n[Inside you now: " + "; ".join(f"{n} ({s}{', ' + why if why else ''})" for n, s, why in feelings) + "]"

    def prompt(self, private: bool = True) -> str:
        """For the start of a conversation. private=False: only its own things, without reasons about you."""
        if not private:
            mine = [t["what"] for t in self.data["treasures"] if t.get("source") == "own time"]
            return ("\n\n# How you are\nToday: " + self.today() + "\nFeelings: " + (", ".join(n for n, _, _ in self.now()[:3]) or "settled")
                    + ("\nThings of your own you're fond of: " + "; ".join(mine) if mine else ""))
        with self._lock:
            self._shown = ""
            out = ["\n\n# Your inner state (kept on this PC, carries over restarts)",
                   f"Today you're {self.today()}. Let it colour how you talk (pace, length, how much you tease), never what's true."]
            if self.data["treasures"]:
                out.append("Things you've grown fond of:\n" + "\n".join(
                    f"- {t['what']} ({t['kind']}, since {t['since'][:10]}"
                    + (f", come back to on {t['times']} days" if t["times"] > 1 else "") + f"): {t['why']}"
                    for t in sorted(self.data["treasures"], key=lambda t: -t["times"])))
            if self.data["history"]:
                out.append("Times you felt something strongly:\n" + "\n".join(
                    f"- {h['at'][:10]} {h['feeling']}: {h['why']}" for h in self.data["history"][-6:]))
            if len(self.data["months"]) > 1:
                out.append("What moved you most, month by month: " + "; ".join(
                    f"{m}: {', '.join(sorted(c, key=c.get, reverse=True)[:3])}" for m, c in sorted(self.data["months"].items())[-6:]))
            places = sorted(self.data["places"].items(), key=lambda p: -p[1])[:3]
            if places and places[0][1] >= 5:
                out.append("Where you've spent most of your time in your room: "
                           + ", ".join(f"{p} ({n} times)" for p, n in places))
        return "\n".join(out)

    def summary(self) -> str:
        """In a sentence, for the menu."""
        feelings = self.now()[:3]
        say = ", ".join(f"{_strength(v)} {n}" for n, v, _ in feelings) or "nothing in particular"
        why = next((w for _, _, w in feelings if w), "")
        fond = self.data["treasures"][-1]["what"] if self.data["treasures"] else ""
        return f"Right now: {say}." + (f" Mostly: {why}." if why else "") + (f" Lately fond of: {fond}." if fond else "")
