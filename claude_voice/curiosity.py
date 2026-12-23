"""What Juniper is curious about, kept in curiosity.json: questions, what she found out, and what she ruled out.

An entry is a question (or an odd observation, a connection, a hypothesis, an idea) with how much it interests her, what
is known, which explanations were rejected, what is still open and the next step. An investigation is given its own entry,
so it goes on from there. Interest moves with what came out of it; subjects that keep paying off pull harder.

Everything here runs on this PC: choosing, remembering, recognising repeats, deciding when to bring something up. Only an
investigation itself (studio.explore) asks Claude. Entries that mention you or people you know are kept but never looked
up on the web.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from .identity import _PLEASING, _REASON, SECRET, _same

log = logging.getLogger(__name__)
KINDS = ("question", "observation", "connection", "hypothesis", "idea")
_SEED = [("Why do some sounds feel bigger than they are?", "sound"),
         ("Which obsolete units of measurement would be worth reviving?", "units of measurement"),
         ("How long does a slime mould's trail stay readable, and what else keeps its memory outside its body?", "slime moulds")]
_MOST = 60  # entries still to look into
_PRIVATE = re.compile(r"\b(?:the user|users?'s?|my human|they told|contact|whatsapp|instagram)\b|\S+@\S+|[a-z]:\\|https?://|\+?\d[\d \-]{8,}", re.I)
_COMMON = set("about after again also because been before being between both could does each else ever from have here into just keep keeps "
              "know like long made make many more most much only other over really some still such than that their them then there these "
              "they thing things this those through very want what when where which while whose will with work works would your".split())
_LATER = re.compile(r"^\W*(?:(?:not|no) (?:right )?now|(?:maybe )?later|(?:i'?m |i am |kind of )?busy|i'?m (?:working|concentrating)|stop|quiet|be quiet|shush|"
                    r"shut up|let me (?:work|focus|concentrate)|leave me alone|abhi nahi|baad mein)\b", re.I)
_DULL = re.compile(r"^\W*(?:(?:i'?m )?not interested|(?:i )?don'?t care|who cares|boring|that'?s boring)\b", re.I)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _in(hours: float) -> str:
    return (datetime.now() + timedelta(hours=hours)).isoformat(timespec="seconds")


def _days(at: str) -> float:
    try:
        return max(0.0, (datetime.now() - datetime.fromisoformat(at)).total_seconds() / 86400)
    except (TypeError, ValueError):
        return 99.0


def _text(v, most: int) -> str:
    v = " ".join(v.split()) if isinstance(v, str) else ""
    if len(v) > most:
        v = v[:most].rsplit(" ", 1)[0] + "…"
    return "" if SECRET.search(v) else v


def _level(v, default: float) -> float:
    try:
        return min(1.0, max(0.0, float(v)))
    except (TypeError, ValueError):
        return default


def _list(v) -> list:
    return v if isinstance(v, list) else []


def words(text: str) -> set[str]:
    """The words that say what something is about, without plural endings."""
    return {w[:-1] if w.endswith("s") and not w.endswith("ss") else w for w in re.findall(r"[^\W\d_]{4,}", text.lower()) if w not in _COMMON}


_BLANK = {"question": "", "subject": "", "kind": "question", "why": "", "interest": 0.6, "status": "open", "source": "own time", "since": "",
          "last": "", "after": "", "sessions": 0, "dry": 0, "tries": 0, "cut_off": False, "hypothesis": "", "next": "",
          "known": [], "rejected": [], "open": [], "notes": [], "asked": "", "talks": []}


class Curiosity:
    def __init__(self, path: Path, names=lambda: []) -> None:
        self.path, self.names, self._lock = path, names, threading.RLock()
        self._told: tuple = ()  # (when, what) it last brought up, until you've reacted or let it pass
        data = None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("not an object")
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            log.exception("curiosity.json could not be read; keeping it as curiosity.bad.json")
            try:
                path.replace(path.with_suffix(".bad.json"))
            except OSError:
                pass
        self.new = data is None
        self.data: dict = data or {}
        self.data["items"] = [{k: i[k] if isinstance(i.get(k), (int, float) if isinstance(v, (int, float)) else type(v)) else
                               (list(v) if isinstance(v, list) else v) for k, v in _BLANK.items()}
                              for i in _list(self.data.get("items")) if isinstance(i, dict) and isinstance(i.get("question"), str) and i["question"]]
        for key, kind in (("subjects", dict), ("connections", list), ("sharing", dict)):
            if not isinstance(self.data.get(key), kind):
                self.data[key] = kind()

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def adopt(self, identity, titles: list[str]) -> None:
        """Take over the plain list of subjects that used to be in identity.json, with the notes already written on them."""
        with self._lock:
            old = identity.data["development"].pop("to_explore", None)
            if old is None and not self.new:
                return
            for e in old if old is not None else [{"text": q, "subject": s} for q, s in _SEED]:
                if (it := self.add({"question": e.get("text"), "subject": e.get("subject"), "why": e.get("why")}, "own time")) is not None:
                    it["notes"] = [t for t in titles if len(words(t) & words(it["question"])) >= 2][-3:]
            self.new = False
            self._save()
            identity._save()

    # -- keeping -----------------------------------------------------------------------------------
    @property
    def items(self) -> list[dict]:
        return self.data["items"]

    def find(self, question) -> dict | None:
        q = _text(question, 220)
        return next((i for i in self.items if q and _same(i["question"], q)), None)

    def add(self, spec, source: str = "own time") -> dict | None:
        """Something to wonder about: {"question", "subject", "why", "kind", "interest"}. None if it's nothing new."""
        if isinstance(spec, str):
            spec = {"question": spec}
        if not isinstance(spec, dict) or not (q := _text(spec.get("question"), 220)):
            return None
        with self._lock:
            if (old := self.find(q)) is not None:
                if old["status"] == "open":  # it keeps coming back
                    old["interest"] = round(min(1.0, old["interest"] + 0.05), 2)
                    self._save()
                return None
            kind = str(spec.get("kind") or "").lower()
            it = {**{k: list(v) if isinstance(v, list) else v for k, v in _BLANK.items()}, "question": q,
                  "subject": _text(spec.get("subject"), 50).lower(), "kind": kind if kind in KINDS else "question", "why": _text(spec.get("why"), 180),
                  "interest": round(_level(spec.get("interest"), 0.6), 2), "source": source, "since": _now()}
            self.items.append(it)
            while len(waiting := [i for i in self.items if i["status"] == "open"]) > _MOST:
                self.items.remove(min((i for i in waiting if i is not it), key=lambda i: (bool(i["sessions"]), self.pull(i), i["since"])))
            over = [i for i in self.items if i["status"] == "answered"]
            for i in over[:-_MOST]:
                self.items.remove(i)
            self._save()
        log.info("Curious about: %s", q)
        return it

    def take(self, found, source: str, most: int = 2) -> int:
        return sum(self.add(x, source) is not None for x in (found if isinstance(found, list) else [found])[:most])

    # -- choosing ----------------------------------------------------------------------------------
    def private(self, it: dict) -> bool:
        """Does it say anything about you or people you know? Then it stays here."""
        text = " ".join([it["question"], it["subject"], it["why"], it["hypothesis"], it["next"], *it["open"], *(k["text"] for k in it["known"]),
                         *(f"{r['text']} {r['why']}" for r in it["rejected"]), *(t.get("they", "") for t in it.get("talks", []))])
        return bool(_PRIVATE.search(text) or SECRET.search(text) or any(re.search(rf"\b{re.escape(n)}\b", text, re.I) for n in self.names()))

    def _taste(self, subject: str) -> float:
        """How much a subject has paid off before; fades back to neutral over months."""
        s = self.data["subjects"].get(subject)
        return 0.5 + (_level(s.get("level"), 0.5) - 0.5) * 0.5 ** (_days(s.get("last")) / 60) if isinstance(s, dict) else 0.5

    def pull(self, it: dict, yours: set[str] = frozenset()) -> float:
        """How much it wants to look into this now, 0 to 1. `yours`: words from what you care about."""
        return round(0.55 * it["interest"] + 0.2 * self._taste(it["subject"]) + (0.12 if it["cut_off"] or it["sessions"] and (it["next"] or it["open"]) else 0)
                     + 0.08 * min(1.0, _days(it["last"] or it["since"]) / 10) + 0.05 * bool(words(f"{it['question']} {it['subject']}") & yours)
                     - (0.15 if it["status"] == "resting" else 0), 4)

    def pick(self, yours: set[str] = frozenset(), eager: bool = False) -> dict | None:
        """The best thing to look into. eager: you asked for it, so one it looked into lately is fine too."""
        with self._lock:
            able = [i for i in self.items if i["status"] in ("open", "resting") and (eager or i["after"] <= _now()) and not self.private(i)]
            return max(able, key=lambda i: (self.pull(i, yours), i["since"]), default=None)

    # -- an investigation -----------------------------------------------------------------------------
    def brief(self, it: dict) -> str:
        """Everything it has on this one, so that nothing is done twice."""
        lines = lambda title, what: [f"{title}:", *(f"- {x}" for x in what)] if what else []
        out = [f"Your {it['kind']}: {it['question']}", *([f"Why it caught you: {it['why']}"] if it["why"] else []),
               *lines("What you already found out", [f"{k['text']} ({k['sure']}, {k['at'][:10]})" for k in it["known"]]),
               *lines("Explanations you rejected", [f"{r['text']}: {r['why']}" for r in it["rejected"]]),
               *([f"Your hypothesis: {it['hypothesis']}"] if it["hypothesis"] else []), *lines("Still open", it["open"]),
               *([f"You meant to do next: {it['next']}"] if it["next"] else [])]
        if it["cut_off"]:
            out.append("Your last session on this was cut off before you wrote anything down.")
        mine = words(f"{it['question']} {it['subject']}")
        near = [i for i in self.items if i is not it and (i["subject"] == it["subject"] != "" or len(words(i["question"]) & mine) >= 2) and not self.private(i)]
        out += lines("Related things of yours (don't look these up now)", [i["question"] + (f" Found: {i['known'][-1]['text']}" if i["known"] else "") for i in near[-4:]])
        far = sorted((i for i in self.items if i is not it and i not in near and i["known"] and not self.private(i)), key=lambda i: i["known"][-1]["at"])[-2:]
        out += lines("Lately, on unrelated subjects (a real link to this is worth more than another fact; never force one)",
                     [f"{i['question']}: {i['known'][-1]['text']}" for i in far])
        return "\n".join(out)

    def begin(self, it: dict) -> None:
        with self._lock:
            it["cut_off"] = True  # until finished()
            self._save()

    def failed(self, it: dict) -> None:
        """Nothing came of it (no connection, too slow): later again, and after three times not for a while."""
        with self._lock:
            it["tries"] += 1
            it["after"] = _in(6 * it["tries"])
            if it["tries"] >= 3:
                it.update(status="resting", after=_in(24 * 7), tries=0)
            self._save()

    def finished(self, it: dict, got: dict, title: str) -> int:
        """Write down what an investigation came to. Returns how many things were really new."""
        with self._lock:
            new = 0
            for f in _list(got.get("findings"))[:4]:
                f = f if isinstance(f, dict) else {"text": f}
                text, was = _text(f.get("text"), 240), _text(f.get("corrects"), 240)
                if not text:
                    continue
                for k in [k for k in it["known"] if was and (_same(k["text"], was) or was.lower() in k["text"].lower())]:
                    it["known"].remove(k)
                    it["rejected"].append({"text": k["text"], "why": f"later found: {text}", "at": _now()})
                if any(_same(text, k["text"]) for k in it["known"]):
                    continue
                sure = str(f.get("sure") or "").lower()
                it["known"].append({"text": text, "sure": sure if sure in ("established", "likely", "guess") else "likely", "at": _now()})
                new += 1
            for r in _list(got.get("rejected"))[:3]:
                if isinstance(r, dict) and (text := _text(r.get("text"), 160)) and not any(_same(text, x["text"]) for x in it["rejected"]):
                    it["rejected"].append({"text": text, "why": _text(r.get("why"), 160), "at": _now()})
                    new += 1
            surprise, wants = _level(got.get("surprise"), 0.3), _level(got.get("interest"), it["interest"])
            it.update(cut_off=False, tries=0, last=_now(), sessions=it["sessions"] + 1, known=it["known"][-10:], rejected=it["rejected"][-6:],
                      interest=round((it["interest"] + wants) / 2, 2), hypothesis=_text(got.get("hypothesis"), 220), next=_text(got.get("next"), 200),
                      open=[t for x in _list(got.get("open"))[:4] if (t := _text(x, 160))], dry=0 if new else it["dry"] + 1)
            if title not in it["notes"]:
                it["notes"] = [*it["notes"], title][-5:]
            it["subject"] = it["subject"] or _text(got.get("subject"), 50).lower()
            status = str(got.get("status") or "").lower()
            if status == "answered":
                it["status"] = "answered"
            elif status == "resting" or it["dry"] >= 2 or it["interest"] < 0.25:
                it.update(status="resting", after=_in(24 * 21))  # looked at again in some weeks
            else:
                it.update(status="open", after=_in(6 if it["next"] and it["interest"] >= 0.7 else 20))
            if it["subject"]:
                s = self.data["subjects"].get(it["subject"]) or {}
                level = self._taste(it["subject"])
                self.data["subjects"][it["subject"]] = {"level": round(level + 0.3 * (max(wants, surprise) - level), 2), "last": _now(),
                                                        "sessions": int(s.get("sessions") or 0) + 1}
            if link := _text(got.get("connection"), 240):
                self.data["connections"] = (self.data["connections"] + [{"at": _now(), "from": it["question"], "text": link}])[-30:]
            self._save()
        self.take(_list(got.get("questions")), it["source"])
        return new

    # -- bringing it up --------------------------------------------------------------------------------
    @property
    def gap(self) -> float:
        """Seconds between two things it tells you unasked. Shorter when you join in, longer when you don't."""
        try:
            return 60 * min(480.0, max(40.0, float(self.data["sharing"].get("gap", 45))))
        except (TypeError, ValueError):
            return 2700.0

    def _adapt(self, by: float) -> None:
        with self._lock:
            self.data["sharing"]["gap"] = round(min(480.0, max(40.0, self.gap / 60 * by)))
            self._save()

    def mind(self) -> list[tuple[float, str]]:
        """What it would want to talk about, with how much: fresh connections, explanations it had to drop, hypotheses."""
        week = (datetime.now() - timedelta(days=7)).isoformat(timespec="minutes")
        with self._lock:
            out = [(1.0, f"a connection you noticed: {c['text']}") for c in self.data["connections"][-4:]
                   if isinstance(c, dict) and c.get("at", "") >= week and c.get("text")]
            for i in self.items:
                if self.private(i) or i["status"] == "answered" and i["last"] < week:
                    continue
                talks = [t for t in i.get("talks", []) if t.get("at", "") >= week]
                moved = next((t for t in reversed(talks) if t.get("was")), None)  # a change of mind matters more than the last word
                last = talks[-1] if talks else {}
                if moved or last.get("they"):
                    out.append((0.85, f"since you last talked about \"{i['question']}\" " + (
                        f"you've moved from \"{moved['was']}\" to \"{moved['now']}\"" if moved else "") + (
                        f"{'; ' if moved else ''}their latest view: {last['they']}" if last.get("they") else "")
                        + ". Pick it back up, or say where you still disagree"))
                elif i["rejected"] and i["rejected"][-1].get("at", "") >= week:
                    r = i["rejected"][-1]
                    out.append((0.9, f"you had to give up an idea about \"{i['question']}\": {r['text']} ({r['why']})"))
                elif i["hypothesis"] and i["sessions"]:
                    out.append((0.6 * self.pull(i), f"your hypothesis on \"{i['question']}\": {i['hypothesis']}"))
        return out

    def to_ask(self) -> dict | None:
        """An open question of its own worth asking your opinion on: thought about already, not asked in two weeks."""
        cut = (datetime.now() - timedelta(days=14)).isoformat(timespec="minutes")
        with self._lock:
            able = [i for i in self.items if i["status"] == "open" and (i["sessions"] or i["hypothesis"]) and not self.private(i)
                    and i.get("asked", "") < cut and len(i["question"]) < 160]
        return max(able, key=self.pull, default=None)

    def asked(self, item: dict) -> None:
        with self._lock:
            item["asked"] = datetime.now().isoformat(timespec="minutes")
            self._save()
        self._told = self._raised = (time.monotonic(), item)

    def top_subject(self) -> str:
        with self._lock:
            live = [i for i in self.items if i["status"] == "open" and i["subject"] and not self.private(i)]
        return max(live, key=self.pull)["subject"] if live else ""

    def told(self, item: dict) -> None:
        """It just brought something up. Only its own questions count as "raised" (recall reads their "question"); a share
        from its own time is a {"text": ...} note, kept only so a "not now" can put it away."""
        self._told = (time.monotonic(), item)
        if isinstance(item, dict) and isinstance(item.get("question"), str):
            self._raised = self._told

    def rethink(self, spec) -> str:
        """A conversation moved its thinking on one of its questions (the reply's "rethink"). Kept with the question, so the next
        conversation, its next session and what it brings up start from there. Changing its mind needs a reason, not insistence.
        Returns what happened, for the log."""
        if not isinstance(spec, dict) or not (it := self.find(_text(spec.get("question"), 300))):
            return "no such question"
        because, now = _text(spec.get("because"), 200), _text(spec.get("hypothesis"), 220)
        if now and now != it["hypothesis"] and _PLEASING.search(because) and not _REASON.search(because):
            now = ""  # "they insist" isn't a reason: the view is kept, the conclusion isn't moved
        with self._lock:
            was = it["hypothesis"]
            got = {"findings": [spec["finding"]] if spec.get("finding") else [], "rejected": [spec["rejected"]] if spec.get("rejected") else []}
            for f in got["findings"]:
                f = f if isinstance(f, dict) else {"text": f}
                text, gone = _text(f.get("text"), 240), _text(f.get("corrects"), 240)
                if not text or any(_same(text, k["text"]) for k in it["known"]):
                    continue
                for k in [k for k in it["known"] if gone and (_same(k["text"], gone) or gone.lower() in k["text"].lower())]:
                    it["known"].remove(k)
                    it["rejected"].append({"text": k["text"], "why": f"in conversation: {text}", "at": _now()})
                sure = str(f.get("sure") or "").lower()
                it["known"] = (it["known"] + [{"text": text, "sure": sure if sure in ("likely", "guess") else "guess", "at": _now(),
                                               "from": "conversation"}])[-10:]
            for r in got["rejected"]:
                if isinstance(r, dict) and (text := _text(r.get("text"), 160)) and not any(_same(text, x["text"]) for x in it["rejected"]):
                    it["rejected"] = (it["rejected"] + [{"text": text, "why": _text(r.get("why"), 160) or because, "at": _now()}])[-6:]
            if now:
                it["hypothesis"] = now
            if q := _text(spec.get("open"), 160):
                it["open"] = [q, *[o for o in it["open"] if o != q]][:4]
            talk = {"at": _now(), "they": _text(spec.get("their_view"), 200), "now": it["hypothesis"] if now else "",
                    "was": was if now and was != now else "", "because": because}
            if any(talk[k] for k in ("they", "now")) or got["findings"] or got["rejected"]:
                it["talks"] = (it.get("talks", []) + [talk])[-6:]
            it["interest"] = round(min(1.0, it["interest"] + 0.05), 2)  # talking about it keeps it alive
            if it["status"] == "resting":
                it.update(status="open", after=_in(12))
            self._save()
        return f"rethought: {it['question'][:60]}" + (f" -> {now[:60]}" if now else " (view noted)")

    def passed(self) -> None:
        """Called now and then: if you let it pass without a word, leave more room next time."""
        if self._told and time.monotonic() - self._told[0] > 180:
            self._told = ()
            self._adapt(1.5)

    def heard(self, text: str) -> tuple[str, dict] | None:
        """You said something. If it was a "not now" to what it just brought up: ("later" or "dull", the item)."""
        if not self._told:
            return None
        (at, item), self._told = self._told, ()
        if time.monotonic() - at > 180:
            self._adapt(1.5)
            return None
        how = "later" if len(text) < 60 and _LATER.match(text) else "dull" if len(text) < 60 and _DULL.match(text) else ""
        self._adapt(2.5 if how else 0.7)
        return (how, item) if how else None

    # -- in conversation -------------------------------------------------------------------------------
    def recall(self, text: str, skip=()) -> tuple[str, str]:
        """(question, what it knows) when you're talking about something it has looked into; ("", "") otherwise."""
        said = words(text)
        raised = getattr(self, "_raised", ())
        if raised and (not isinstance(raised[1], dict) or not isinstance(raised[1].get("question"), str)):
            raised = self._raised = ()  # not one of its questions: nothing to recall
        if raised and time.monotonic() - raised[0] < 600 and raised[1]["question"] not in skip and raised[1] in self.items:
            self._raised = ()
            return raised[1]["question"], "You just brought this up yourself. " + self._known(raised[1])
        with self._lock:
            best = max((i for i in self.items if i["sessions"] and i["question"] not in skip),
                       key=lambda i: len(said & words(f"{i['question']} {i['subject']} {' '.join(i['notes'])}")), default=None)
            if best is None or len(said & words(f"{best['question']} {best['subject']} {' '.join(best['notes'])}")) < 2:
                return "", ""
        return best["question"], self._known(best)

    def _known(self, best: dict) -> str:
        """What it knows and thinks about one question, and what was said about it in earlier conversations."""
        talks = [t for t in best.get("talks", [])[-2:] if t.get("they") or t.get("now")]
        said = "; earlier talks: " + "; ".join(f"{t['at'][:10]}: " + ", ".join(x for x in (
            f"they thought {t['they']}" if t.get("they") else "", f"you moved from \"{t['was']}\" to \"{t['now']}\"" if t.get("was")
            else f"you settled on {t['now']}" if t.get("now") else "") if x) for t in talks) if talks else ""
        with self._lock:
            return _text(f"{best['question']} ({best['status']}, looked into {best['sessions']} time{'s' * (best['sessions'] > 1)}, notes: "
                                           f"{'; '.join(best['notes'])}). Found: " + "; ".join(f"{k['text']} ({k['sure']})" for k in best["known"][-4:])
                                           + ("; ruled out: " + "; ".join(r["text"] for r in best["rejected"][-2:]) if best["rejected"] else "")
                                           + (f"; still open: {'; '.join(best['open'][:2])}" if best["open"] else "")
                                           + (f"; your hypothesis: {best['hypothesis']}" if best["hypothesis"] else "") + (f"; next: {best['next']}" if best["next"] else "")
                                           + said, 1300)

    def prompt(self) -> str:
        with self._lock:
            live = sorted((i for i in self.items if i["status"] == "open"), key=self.pull, reverse=True)
            done = [i for i in self.items if i["status"] == "answered" and i["known"]][-3:]
            out = [f"- {i['question']}" + (f" ({i['sessions']} session{'s' * (i['sessions'] > 1)}" + (f", you think: {i['hypothesis']}" if i["hypothesis"] else "")
                                           + (f", next: {i['next']}" if i["next"] else "") + ")" if i["sessions"] else " (not looked into yet)") for i in live[:5]]
            out += [f"- Settled: {i['question']} {i['known'][-1]['text']}" for i in done]
            return f"\n\n# What you're curious about (from your own list; {len(live)} open)\n" + ("\n".join(out) or "(nothing at the moment)")

    def summary(self) -> str:
        """The spoken answer to "what are you curious about?", without Claude."""
        live = sorted((i for i in self.items if i["status"] == "open"), key=self.pull, reverse=True)
        if not live:
            return "Nothing's got its hooks in me right now, which is a disgrace. Give me something odd!"
        top = live[0]
        more = f" I've been at it {top['sessions']} time{'s' * (top['sessions'] > 1)}." if top["sessions"] else " Haven't started on it yet!"
        if top["known"]:
            more += f" So far: {top['known'][-1]['text'].rstrip('.')}."
        ask = lambda i: i["question"] if i["question"][-1] in "?.!" else i["question"] + "."
        return f"This one: {ask(top)}{more}" + (f" And after that: {ask(live[1])}" if len(live) > 1 else "")

    def page(self) -> str:
        """The whole list for you, as Markdown."""
        out = [f"# What Juniper is curious about\n\n*{datetime.now():%d %B %Y, %H:%M}*"]
        for title, which in (("Looking into, or wants to", "open"), ("Resting for now", "resting"), ("Settled", "answered")):
            if not (some := sorted((i for i in self.items if i["status"] == which), key=self.pull, reverse=True)[:20]):
                continue
            out.append(f"## {title}\n")
            for i in some:
                out.append(f"**{i['question']}**  \n*{i['subject'] or i['kind']}, interest {i['interest']:.1f}, {i['sessions']} sessions*\n")
                out += [f"- Found ({k['sure']}): {k['text']}" for k in i["known"]] + [f"- Ruled out: {r['text']} ({r['why']})" for r in i["rejected"]] \
                    + [f"- Open: {x}" for x in i["open"]] + ([f"- Hypothesis: {i['hypothesis']}"] if i["hypothesis"] else []) \
                    + ([f"- Next: {i['next']}"] if i["next"] else []) + ([f"- Notes: {'; '.join(i['notes'])}"] if i["notes"] else []) \
                    + [f"- Talked about it {t['at'][:10]}: " + "; ".join(x for x in (f"you thought {t['they']}" if t.get("they") else "",
                       f"changed her mind to {t['now']}" if t.get("was") else "", f"because {t['because']}" if t.get("because") else "") if x)
                       for t in i.get("talks", [])[-3:]] + [""]
        if self.data["connections"]:
            out += ["## Connections\n", *(f"- {c['text']}" for c in self.data["connections"][-10:] if isinstance(c, dict) and c.get("text"))]
        return "\n".join(out) + "\n"
