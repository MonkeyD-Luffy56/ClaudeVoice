"""The mascot's expression library: short animations described as data, so new ones need no new code.

An expression is a few steps over time. Each step names only what it changes (eyes, mouth, arms...), so it
layers over whatever the mascot is already doing: it keeps breathing, blinking and talking. The rig springs
from one step to the next, which makes every transition smooth. Claude can add its own; they're checked
here, kept in expressions.json, and drawn from the same body parts, so the mascot always looks like itself.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path

from . import sprites

log = logging.getLogger(__name__)

EYES = ("open", "wide", "half", "closed", "happy", "sad", "angry", "wink", "sparkle", "up", "squint", "skeptic",
        "laugh", "x")
MOUTHS = ("none", "small", "open", "smile", "frown", "grin", "tongue", "wobble")
LEGS = ("stand", "sit", "tap")
BODIES = ("normal", "tall", "squash")
PROPS = ("none", "question", "dots", "spark", *(p for p in sprites.PROPS if p not in ("question", "dots", "spark", "poof")),
         "sunglasses")
_CHOICES = {"eyes": EYES, "mouth": MOUTHS, "arms": tuple(sprites._ARMS), "legs": LEGS, "body": BODIES, "prop": PROPS}
_RANGES = {"look": (-1, 1), "look_y": (-1, 1), "tilt": (-0.2, 0.2), "bob": (0, 1)}
ABOUT = ("context", "face", "eye_position", "posture", "movement", "transition")
MAX_CUSTOM = 40


def _e(seconds: float, steps: list, context: str, loop: bool = True, idle: bool = False) -> dict:
    return {"duration": seconds, "steps": steps, "context": context, "loop": loop, "idle": idle}


BUILTIN: dict[str, dict] = {
    "thinking": _e(3.2, [dict(t=0, eyes="up", look=-1, arms="down", tilt=-.06, prop="dots"),
                         dict(t=1.6, look=1, tilt=.06)], "working something out"),
    "analysing": _e(3.6, [dict(t=0, eyes="squint", look=1, look_y=0, arms="out", prop="magnifier", tilt=.08),
                          dict(t=1.3, look_y=1), dict(t=2.4, look=-1, look_y=0, tilt=-.04)], "studying data or a screen"),
    "inspecting": _e(4.4, [dict(t=0, eyes="wide", look=1, tilt=.14, arms="point"), dict(t=1.4, eyes="squint", look_y=1),
                           dict(t=2.4, prop="magnifier", arms="out"), dict(t=3.7, prop="none", eyes="wide", tilt=0)],
                     "something odd nearby", loop=False, idle=True),
    "amused": _e(2.2, [dict(t=0, eyes="laugh", mouth="grin", arms="down", bob=0), dict(t=.18, bob=1), dict(t=.36, bob=0),
                       dict(t=.54, bob=1), dict(t=.72, bob=0, eyes="happy", mouth="smile")], "something is funny"),
    "confused": _e(3.0, [dict(t=0, eyes="skeptic", mouth="small", tilt=-.13, arms="shrug", prop="question"),
                         dict(t=1.6, tilt=.1, arms="down")], "that doesn't add up"),
    "disagreeing": _e(2.8, [dict(t=0, eyes="half", mouth="small", arms="hips", look=-1, tilt=-.04),
                            dict(t=.22, look=1, tilt=.04), dict(t=.44, look=-1, tilt=-.04), dict(t=.66, look=0, tilt=0)],
                      "shaking its head: no"),
    "skeptical": _e(3.0, [dict(t=0, eyes="skeptic", mouth="small", arms="hips", tilt=.1), dict(t=2.0, tilt=.05)],
                    "not convinced yet"),
    "focused": _e(3.4, [dict(t=0, eyes="squint", mouth="none", arms="down", look=0, look_y=1),
                        dict(t=2.6, mouth="tongue")], "concentrating"),
    "eureka": _e(2.2, [dict(t=0, eyes="wide", mouth="open", body="tall", arms="up", prop="spark"),
                       dict(t=.5, body="normal", eyes="sparkle", mouth="grin"), dict(t=1.4, arms="out")],
                 "a discovery worth standing up for", loop=False),
    "pondering": _e(5.0, [dict(t=0, eyes="up", look=1, arms="down", tilt=.07), dict(t=1.8, prop="dots"),
                          dict(t=3.6, prop="none", eyes="open", look=-1, tilt=-.04, mouth="small"),
                          dict(t=4.4, mouth="smile", look=0, tilt=0)], "a question of its own", loop=False, idle=True),
    "noticing": _e(2.6, [dict(t=0, look=-1, eyes="wide", tilt=-.1), dict(t=1.0, look=1, tilt=.1),
                         dict(t=1.9, look=0, tilt=0, eyes="open")], "a small movement somewhere", loop=False, idle=True),
    "nodding": _e(1.6, [dict(t=0, look_y=1, bob=1, eyes="closed"), dict(t=.2, look_y=0, bob=0, eyes="open"),
                        dict(t=.4, look_y=1, bob=1), dict(t=.6, look_y=0, bob=0, mouth="smile")], "agreed", loop=False),
}


def check(spec) -> tuple[dict | None, str]:
    """A cleaned-up copy of a proposed expression, or None and what's wrong with it."""
    if not isinstance(spec, dict):
        return None, "not an object"
    name = re.sub(r"[^a-z0-9 _-]", "", str(spec.get("name") or "").lower()).strip()[:32]
    if not name:
        return None, "no name"
    if name in BUILTIN:
        return None, f"{name} is built in"
    try:
        seconds = min(12.0, max(0.6, float(spec.get("duration", 2.5))))
    except (TypeError, ValueError):
        return None, "duration isn't a number"
    steps = []
    for raw in (spec.get("steps") if isinstance(spec.get("steps"), list) else [])[:16]:
        if not isinstance(raw, dict):
            return None, "a step isn't an object"
        try:
            step = {"t": round(min(seconds, max(0.0, float(raw.get("t", 0)))), 2)}
            for key, (lo, hi) in _RANGES.items():
                if key in raw:
                    value = min(hi, max(lo, float(raw[key])))
                    step[key] = value if key == "tilt" else round(value)
        except (TypeError, ValueError):
            return None, "a step has a number that isn't one"
        for key, allowed in _CHOICES.items():
            if key in raw:
                value = str(raw[key] or "none").lower()
                if value not in allowed:
                    return None, f"{key} can't be {value[:20]!r}"
                step[key] = value
        if "blush" in raw:
            step["blush"] = bool(raw["blush"])
        if steps and step["t"] - steps[-1]["t"] < 0.08 and step["t"] >= steps[-1]["t"]:
            step["t"] = round(steps[-1]["t"] + 0.08, 2)  # no strobing
        steps.append(step)
    steps.sort(key=lambda s: s["t"])
    if not steps or all(len(s) == 1 for s in steps):
        return None, "no steps"
    out = {"name": name, "duration": seconds, "loop": bool(spec.get("loop")), "idle": bool(spec.get("idle")),
           "steps": steps}
    out.update({k: " ".join(str(spec.get(k) or "").split())[:160] for k in ABOUT})
    return out, ""


class Library:
    def __init__(self, path: Path) -> None:
        self.path, self._lock = path, threading.Lock()
        self.custom: dict[str, dict] = {}
        try:
            for spec in json.loads(path.read_text(encoding="utf-8")):
                good, why = check(spec)
                if good:
                    self.custom[good["name"]] = good
                else:
                    log.warning("Skipped an expression: %s", why)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            log.exception("expressions.json could not be read")

    def get(self, name: str) -> dict | None:
        name = str(name or "").strip().lower()
        return BUILTIN.get(name) or self.custom.get(name)

    def names(self) -> list[str]:
        return [*BUILTIN, *self.custom]

    def for_idle(self) -> list[str]:
        return [n for n in self.names() if self.get(n)["idle"]]

    def add(self, spec) -> str:
        """Check and save a new expression; returns its name, or "" if it wasn't usable."""
        good, why = check(spec)
        if not good:
            log.info("New expression turned down: %s", why)
            return ""
        with self._lock:
            custom = dict(self.custom)
            if good["name"] not in custom and len(custom) >= MAX_CUSTOM:
                custom.pop(next(iter(custom)))
            custom[good["name"]] = good
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(list(custom.values()), ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
            self.custom = custom
        log.info("New expression: %s (%s)", good["name"], good["context"])
        return good["name"]

    def prompt(self) -> str:
        mine = "; ".join(f"{n} ({s['context']})" for n, s in self.custom.items())
        return ("\n\n# Your expression library\nBuilt in: " + ", ".join(BUILTIN) + ". Made by you: " + (mine or "none yet") +
                ".\nA new one is an object: {\"name\", \"context\" (emotional context), \"face\", \"eye_position\", "
                "\"posture\", \"movement\", \"transition\" (short descriptions), \"duration\" (0.6 to 12 seconds), "
                "\"loop\", \"idle\" (true if it also suits quiet moments), \"steps\": [{\"t\": seconds, ...only what "
                "changes}]}. A step can set " +
                "; ".join(f"{k}: {'/'.join(v)}" for k, v in _CHOICES.items()) +
                "; look and look_y: -1, 0 or 1; tilt: -0.2 to 0.2; bob: 0 or 1; blush: true/false. Nothing else can be drawn.")


def at(spec: dict, seconds: float) -> dict | None:
    """What the expression asks for after this many seconds; None when it's over."""
    if seconds >= spec["duration"]:
        if not spec["loop"]:
            return None
        seconds %= spec["duration"]
    now: dict = {}
    for step in spec["steps"]:
        if step["t"] > seconds:
            break
        now.update(step)
    now.pop("t", None)
    return {k: "" if v == "none" else v for k, v in now.items()}
