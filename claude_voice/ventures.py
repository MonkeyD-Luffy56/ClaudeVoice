"""The companion's own projects, and how it decides what to do with its own time.

ventures.json holds its projects (a story, a subject it follows, a small program, a collection...) with a goal, the
next step, how much they still interest it and what really happened in each session. Their files are in the workshop
folder under "Own projects".

Choosing costs nothing and involves no Claude: decide() weighs interest, how long something has waited, what it was
in the middle of, how it feels and what it did last, always the same way for the same situation. "Nothing" is one of
the choices. The last decisions are kept with their reasons.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import config
from .identity import SECRET, _same

log = logging.getLogger(__name__)
KINDS = ("story", "world", "research", "watch", "software", "game", "collection", "journal", "art", "room", "other")
STATUS = ("active", "resting", "finished", "dropped")
ACTIVE = 4  # at once
_PULLS = {  # what each feeling makes more attractive
    "curiosity": ("research", "watch", "explore", "collection"), "excitement": ("software", "game", "explore", "art"),
    "happiness": ("game", "art", "story"), "amusement": ("game", "story"), "nostalgia": ("journal", "story", "world"),
    "sadness": ("journal", "story", "rest"), "disappointment": ("rest", "journal"), "frustration": ("rest", "room"),
    "comfort": ("room", "collection", "world"), "pride": ("software", "art"), "boredom": ("explore", "game"),
    "satisfaction": ("rest", "room"), "anticipation": ("software", "research"), "concern": ("improve",),
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _days(at: str) -> float:
    try:
        return max(0.0, (datetime.now() - datetime.fromisoformat(at)).total_seconds() / 86400)
    except (TypeError, ValueError):
        return 99.0


def _text(v, most: int) -> str:
    v = " ".join(str(v or "").split())[:most]
    return "" if SECRET.search(v) else v


def _share(v, default: float) -> float:
    try:
        return min(1.0, max(0.0, float(v)))
    except (TypeError, ValueError):
        return default


@dataclass
class Option:
    """One thing it could do now."""
    what: str  # rest, reflection, exploration, project or improve
    name: str = ""
    kind: str = "rest"  # for _PULLS
    interest: float = 0.5
    waiting: float = 0.0  # days since it last did this
    ready: bool = False  # the next step is clear, or it was cut off

    @property
    def label(self) -> str:
        return f"{self.what}: {self.name}" if self.name else self.what


def decide(options: list[Option], feelings: list[tuple[str, float]], recent: list[str]) -> tuple[Option, str]:
    """The option that weighs most, and why."""
    scored = []
    for o in options:
        pull = sum(v for n, v in feelings if o.kind in _PULLS.get(n, ()))
        parts = {"it interests me most": 0.5 * o.interest, "it has waited a while": 0.2 * min(1.0, o.waiting / 7),
                 f"it suits how I feel ({', '.join(n for n, _ in feelings if o.kind in _PULLS.get(n, ())) or '-'})": 0.25 * min(1.0, pull),
                 "the next step is clear": 0.1 if o.ready else 0.0}
        less = 0.3 if recent[-1:] == [o.label] else 0.12 if o.label in recent[-3:] else 0.0
        if o.what == "rest":  # doing nothing is better after being busy
            parts = {"nothing is worth it right now": 0.32, "resting suits how I feel": 0.2 * min(1.0, pull),
                     "I've done enough lately": 0.04 * sum(r != "rest" for r in recent[-3:])}
        scored.append((sum(parts.values()) - less, o, max(parts, key=parts.get)))
    score, best, why = max(scored, key=lambda s: (round(s[0], 4), s[1].label))
    return best, f"{why} ({score:.2f})"


class Ventures:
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
            log.exception("ventures.json could not be read; keeping it as ventures.bad.json")
            self.data = {}
            try:
                path.replace(path.with_suffix(".bad.json"))
            except OSError:
                pass
        for key in ("projects", "decisions"):
            if not isinstance(self.data.get(key), list):
                self.data[key] = []
        blank = {"kind": "other", "goal": "", "why": "", "next": "", "every": 0, "interest": 0.5, "status": "resting", "since": _now(),
                 "last": "", "sessions": 0, "progress": [], "source": "with you", "cut_off": False}
        self.data["projects"] = [
            {k: p[k] if isinstance(p.get(k), (int, float) if isinstance(v, (int, float)) else type(v)) else v for k, v in blank.items()}
            | {"name": p["name"], "folder": Path(p["folder"]).name}
            for p in self.data["projects"] if isinstance(p, dict) and isinstance(p.get("name"), str) and p["name"]
            and isinstance(p.get("folder"), str) and Path(p["folder"]).name]
        for p in self.data["projects"]:
            p["progress"] = [e for e in p["progress"] if isinstance(e, dict) and isinstance(e.get("at"), str) and isinstance(e.get("what"), str)]
        self.data["decisions"] = [d for d in self.data["decisions"] if isinstance(d, dict) and isinstance(d.get("at"), str)
                                  and isinstance(d.get("what"), str)]

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    # -- projects --------------------------------------------------------------------------------
    @staticmethod
    def home() -> Path:
        return config.WORKSHOP / "Own projects"

    def all(self, *status: str) -> list[dict]:
        return [p for p in self.data["projects"] if not status or p["status"] in status]

    def find(self, name) -> dict | None:
        name = str(name or "").strip()
        if not name:
            return None
        exact = [p for p in self.data["projects"] if p["name"].lower() == name.lower()]
        return next(iter(exact or [p for p in self.data["projects"] if _same(p["name"], name)
                                   or len(name) > 3 and name.lower() in p["name"].lower()]), None)

    def folder(self, p: dict) -> Path:
        path = self.home() / p["folder"]
        path.mkdir(parents=True, exist_ok=True)
        return path

    def start(self, spec, source: str = "with you") -> dict | None:
        """Begin a project: {"name", "kind", "goal", "why", "next", "every" (days, to look at it regularly)}."""
        if not isinstance(spec, dict):
            return None
        name, goal = _text(spec.get("name"), 60), _text(spec.get("goal"), 300)
        kind = str(spec.get("kind") or "other").lower()
        with self._lock:
            if not name or not goal or self.find(name) or len(self.all("active")) >= ACTIVE:
                return None
            stem = re.sub(r"[^\w \-]", "", name).strip()[:40].rstrip() or "Project"
            taken = {p["folder"].lower() for p in self.data["projects"]}
            folder, n = stem, 2
            while folder.lower() in taken or (self.home() / folder).exists():
                folder, n = f"{stem} {n}", n + 1
            try:
                every = min(60, max(0, int(spec.get("every") or 0)))
            except (TypeError, ValueError):
                every = 0
            p = {"name": name, "kind": kind if kind in KINDS else "other", "goal": goal, "why": _text(spec.get("why"), 200),
                 "next": _text(spec.get("next"), 240), "every": every, "interest": 0.7, "status": "active",
                 "since": _now(), "last": "", "sessions": 0, "progress": [], "folder": folder, "source": source, "cut_off": False}
            self.data["projects"].append(p)
            self._save()
        log.info("Own project started (%s): %s", kind, name)
        return p

    def apply(self, change, source: str = "with you") -> str:
        """A change it decided on: {"op": start, note, rest, resume, finish or drop, "name", ...}."""
        if not isinstance(change, dict):
            return ""
        op = str(change.get("op") or "start").lower()
        if op == "start":
            return "started" if self.start(change, source) else ""
        with self._lock:
            p = self.find(change.get("name"))
            if p is None:
                return ""
            note = _text(change.get("note") or change.get("why"), 240)
            if op == "note":
                if not note:
                    return ""
                p["next"] = _text(change.get("next"), 240) or p["next"]
            elif op in ("rest", "resume", "finish", "drop"):
                if op == "resume" and p["status"] != "active" and len(self.all("active")) >= ACTIVE:
                    return ""
                p["status"] = {"rest": "resting", "resume": "active", "finish": "finished", "drop": "dropped"}[op]
            else:
                return ""
            if source == "with you" and (note or op == "note"):
                p["source"] = source  # it may now hold something from a conversation, so it's worked on offline from here on
            if note:
                p["progress"] = (p["progress"] + [{"at": _now(), "what": f"{op}: {note}"}])[-40:]
            self._save()
        return op

    def begin(self, p: dict) -> None:
        """A session starts. If the app stops before finished(), the project is marked as cut off."""
        with self._lock:
            p["cut_off"] = True
            self._save()

    def finished(self, p: dict, got: dict, changed: int) -> None:
        """Write down what a session came to. How much it still interests it is its own answer, moved halfway at most."""
        with self._lock:
            did = _text(got.get("did"), 300) or "Nothing worth noting."
            p.update(cut_off=False, last=_now(), sessions=p["sessions"] + 1, next=_text(got.get("next"), 240) or p["next"])
            p["interest"] = round((p["interest"] + _share(got.get("interest"), p["interest"])) / 2, 2)
            p["progress"] = (p["progress"] + [{"at": _now(), "what": f"{did} ({changed} file{'' if changed == 1 else 's'} changed)"}])[-40:]
            want = str(got.get("status") or "").lower()
            if want in STATUS:
                p["status"] = want
            elif p["interest"] < 0.2 and p["sessions"] >= 3:
                p["status"] = "resting"  # it lost interest; the files stay
            self._save()

    def failed(self, p: dict) -> None:
        with self._lock:
            p["last"] = _now()
            self._save()

    # -- deciding --------------------------------------------------------------------------------
    def options(self) -> list[Option]:
        out = []
        for p in self.all("active"):
            waited = _days(p["last"] or p["since"])
            if p["every"] and p["last"] and waited < p["every"]:
                continue  # it looks at this one again later
            out.append(Option("project", p["name"], p["kind"], p["interest"], waited, bool(p["next"] or p["cut_off"])))
        return out

    def decisions(self) -> list[dict]:
        return self.data["decisions"]

    def choose(self, others: list[Option], feelings: list[tuple[str, float]]) -> Option:
        best, why = decide([*others, *self.options(), Option("rest")], feelings, [d["what"] for d in self.data["decisions"]])
        with self._lock:
            self.data["decisions"] = (self.data["decisions"] + [{"at": _now(), "what": best.label, "why": why}])[-30:]
            self._save()
        log.info("Own time: chose %s, because %s", best.label, why)
        return best

    def last_decision(self) -> float:
        """Days since it last decided something."""
        return _days(self.data["decisions"][-1]["at"]) if self.data["decisions"] else 99.0

    # -- for Claude ------------------------------------------------------------------------------
    def prompt(self, private: bool = True) -> str:
        with self._lock:
            mine = [p for p in self.all("active", "resting") if private or p["source"] == "own time"]
            lines = [f"- {p['name']} ({p['kind']}, {p['status']}, since {p['since'][:10]}, {p['sessions']} sessions, interest "
                     f"{p['interest']:.1f}): {p['goal']}" + (f" Next: {p['next']}" if p["next"] else "")
                     + (f" Latest, {p['progress'][-1]['at'][:10]}: {p['progress'][-1]['what']}" if p["progress"] else " Nothing done yet.")
                     for p in mine]
            over = [f"{p['name']} ({p['status']})" for p in self.all("finished", "dropped") if private or p["source"] == "own time"][-6:]
            out = "\n\n# Your own projects (yours, not work for the user)\n" + ("\n".join(lines) or "(none at the moment)")
            if over:
                out += "\nOver: " + ", ".join(over)
            if private:
                out += f"\nTheir files: {self.home()}\\<project name>."
                if self.data["decisions"]:
                    out += "\nWhat you lately chose to do with free time: " + "; ".join(
                        f"{d['at'][5:16].replace('T', ' ')} {d['what']}" for d in self.data["decisions"][-5:]) + "."
        return out

    def brief(self, p: dict) -> str:
        """Everything about one project, for a session on it."""
        done = "\n".join(f"- {e['at'][:16].replace('T', ' ')}: {e['what']}" for e in p["progress"][-8:]) or "(nothing yet)"
        return (f"Project: {p['name']} ({p['kind']})\nGoal: {p['goal']}\n" + (f"Why you started it: {p['why']}\n" if p["why"] else "")
                + f"Planned next step: {p['next'] or '(decide yourself)'}\nProgress so far:\n{done}"
                + ("\nYour last session was cut off before it finished: check the files for half-done work first." if p["cut_off"] else ""))

    def summary(self) -> str:
        active = self.all("active")
        if not active:
            return "No projects of my own at the moment."
        top = max(active, key=lambda p: (p["interest"], p["last"]))
        return f"My projects: {', '.join(p['name'] for p in active)}. I like {top['name']} best just now." \
            + (f" Last time I chose: {self.data['decisions'][-1]['what']}." if self.data["decisions"] else "")
