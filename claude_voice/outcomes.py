"""How her talk actually lands, measured here on the PC with no Claude calls (outcomes.json).

    your message -> what kind of moment it is (situation(): asking for detail, a quick question, banter, a hard time,
                    a debate, plain chat; a local guess from the words, never told to you as a fact about you)
    her reply    -> how you reacted next: went on talking, laughed, "too long", "more", "not the time", "let's drop it"...
    she brings something up herself (opening, share, question for your view, screen remark)
                 -> taken up (and how many turns it led to), brushed off, or no reply
    a talk about one of her questions -> she changed her mind with a reason, or kept her view
    she changes her own code -> the rates before, and some days later the rates after: did it help?

Silence is neutral: no reply is kept, but it never counts as falling flat. Nothing is concluded from a handful of
events: a pattern needs at least 3 cases, and rates are smoothed. Only labels and counts are kept, never the words.
It all goes back as a few lines in her instructions (observations, not orders: she keeps her own style) and as
measured lessons, with verdicts on her own changes, for her self-improvement sessions.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger(__name__)

# -- what kind of moment (local guesses from the words) --------------------------------------------------
_SUPPORT = re.compile(r"\b(sad|stressed|anxious|exhausted|lonely|hospital|died|passed away|funeral|broke up|break ?up|can'?t focus|"
                      r"overwhelmed|depress\w*|worried|scared|crying|cried|bad day|rough day|awful day|hate my|i'?m done|burn(ed|t) out|"
                      r"miss (him|her|them)|sick|grief|panic\w*|freak(ing|ed)? out|nervous|terrified|i'?ll fail|failing|"
                      r"can'?t sleep|feel (like )?(a )?(failure|crap|shit|awful|terrible|useless|alone)|heartbroken|fired|laid off)\b", re.I)
_FOLLOW = re.compile(r"^\W*(and|but|so|why|how|what about|then|wait|really|huh|seriously)\b|\?\W*$", re.I)
_LIGHT = re.compile(r"\b(lol|lmao|haha\w*|hehe\w*)\b|😂|🤣", re.I)
# a correction about facts (she was wrong) or about taste (a difference of opinion)?
_FACT = re.compile(r"\d|\bit'?s (actually )?\w+,? not\b|\bnot \w+,? it'?s\b|\bactually it'?s\b|look it up|google it|\bcheck\b|"
                   r"\bfact(s|ually)?\b|\bsource\b|\bwikipedia\b", re.I)
_TASTE = re.compile(r"\b(objectively|best|worst|better|overrated|underrated|taste|i (think|like|love|prefer)|nah|opinion|"
                    r"agree to disagree|matter of)\b", re.I)
_DETAIL = re.compile(r"\b(in detail|explain|walk me through|deep dive|how (does|do|did|come)|why (does|do|did|is|are)|elaborate|"
                     r"tell me (everything|more)|go deep|break (it|this) down|what'?s the difference)\b", re.I)
_QUICK = re.compile(r"\b(quick(ly)?|tl;? ?dr|just tell me|yes or no|short answer|in a word|briefly)\b", re.I)
_DEBATE = re.compile(r"\b(i (think|reckon|bet|disagree)|you'?re wrong|no way|actually,|that'?s not|i don'?t (think|buy)|wrong|"
                     r"prove it|nah,|but what about)\b", re.I)
_BANTER = re.compile(r"\b(lol|lmao|haha\w*|hehe\w*|bruh|dude|you'?re (such|so|a)|shut up|as if|whatever you say)\b|😂|🤣|😏|😜|:p\b", re.I)
SITUATIONS = {"detail": "they ask for an explanation", "quick": "they want a quick answer", "banter": "they're joking around",
              "support": "they seem to be having a hard time", "debate": "they argue a point", "chat": "it's plain chat"}

# -- how they reacted ----------------------------------------------------------------------------------
_WARM = re.compile(r"\b(lol|lmao|rofl|haha\w*|hehe\w*|nice|love (it|that)|interesting|good one|wow|cool|fair (point|enough)|true|"
                   r"fascinating|no way|whoa)\b|😂|🤣|😄|😆", re.I)
_BRUSH = re.compile(r"^\W*(ok(ay)?|k+|hm+|mhm|sure|not now|later|stop|shush|quiet|boring|whatever|meh|no thanks?|nah|shut up)\W*$", re.I)
_SIGNALS = (  # first match wins; the order matters
    ("wrong tone", re.compile(r"\b(not funny|not the time|i'?m (being )?serious|be serious|this isn'?t a joke|read the room)\b", re.I)),
    ("moved on", re.compile(r"\b(let'?s (drop|leave) it|agree to disagree|moving on|you win|forget it|never ?mind|change (the )?subject|"
                            r"let it go|drop it)\b", re.I)),
    ("too long", re.compile(r"\b(too long|tl;? ?dr|shorter|wall of text|keep it short|get to the point|rambl\w+|too much text)\b", re.I)),
    ("wanted more", re.compile(r"\b(more detail|elaborate|go on|tell me more|explain more|go deeper|and then\?|that'?s it\?|more please)\b", re.I)),
    ("repeated yourself", re.compile(r"\b((you )?(already|just) (said|told me|asked)|said that (before|already)|repeating yourself|"
                                     r"stop repeating|heard (that|this) (before|already))\b", re.I)),
    ("wrong", re.compile(r"\b(that'?s (wrong|not (true|right|correct))|you'?re wrong about|incorrect|not what i (said|meant|asked)|"
                         r"you misunderst\w+|you got it wrong|that'?s false)\b", re.I)),
    ("sounded generic", re.compile(r"\b((sound|talk)(s|ing)? like (a|an) (bot|robot|assistant|chatgpt|customer service)|(so|too) formal|"
                                   r"stop being (so )?(formal|polite)|so generic)\b", re.I)),
    ("laughed or warm", _WARM),
)
_BAD = {"wrong tone", "too long", "repeated yourself", "wrong", "sounded generic"}
_WAIT = 900  # an unanswered remark counts as no reply after 15 minutes (neutral)
_DAYS = 14
_MIN = 3  # no pattern from fewer cases than this


def _now() -> datetime:
    return datetime.now()


def situation(text: str, before: str = "chat") -> str:
    """What kind of moment a message looks like: a guess from its words, and from the moment before it when it's a short
    follow-up with nothing of its own ("why though?" after an explanation stays an explanation). "chat" otherwise."""
    t = " ".join(str(text).split())
    if _SUPPORT.search(t):
        return "support"
    short = len(t.split()) <= 8
    if short and before in ("detail", "debate", "support") and not _QUICK.search(t) and (_FOLLOW.search(t) or before == "support"):
        if before != "support" or not _LIGHT.search(t):  # joking after a hard moment: they've lightened up
            return before
    if _QUICK.search(t):
        return "quick"
    if _DETAIL.search(t):
        return "detail"
    if _DEBATE.search(t):
        return "debate"
    if _BANTER.search(t):
        return "banter"
    if len(t.split()) <= 7 and t.endswith("?"):
        return "quick"
    return "chat"


def _size(length: int) -> str:
    return "long" if length > 600 else "short" if length < 160 else "medium"


class Outcomes:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        try:
            got = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            got = {}
        got = got if isinstance(got, dict) else {}
        self.data = {"events": [e for e in got.get("events", []) if isinstance(e, dict)],
                     "pending": got.get("pending") if isinstance(got.get("pending"), dict) else None,
                     "marks": [m for m in got.get("marks", []) if isinstance(m, dict)]}
        self._reply: tuple = ()  # (mode, length, situation) of her last answer
        self._sit = "chat"  # the kind of moment of the message being answered
        self._thread: dict | None = None  # the starter you took up, counting the turns it leads to

    def _save(self) -> None:
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            log.exception("Could not save outcomes.json")

    def _add(self, what: str, mode: str, got: str, size: str = "", sit: str = "") -> dict:
        e = {"at": _now().isoformat(timespec="minutes"), "what": what, "mode": mode, "got": got}
        if size:
            e["size"] = size
        if sit:
            e["sit"] = sit
        self.data["events"] = (self.data["events"] + [e])[-600:]
        return e

    def _settle(self) -> None:
        """A remark nobody answered in time: kept as "no reply", which counts for nothing either way."""
        p = self.data["pending"]
        if p and (_now() - datetime.fromisoformat(p["at"])).total_seconds() > _WAIT:
            self._add(p["what"], p["mode"], "no reply")
            self.data["pending"] = None
        if self._thread and (_now() - self._thread["seen"]).total_seconds() > _WAIT:
            self._thread = None

    # -- what happens ----------------------------------------------------------------------------------
    def raised(self, what: str, mode: str) -> None:
        """She brought something up herself: an opening, a share, a question for your view, a screen remark."""
        with self._lock:
            self._settle()
            if self.data["pending"]:
                self._add(self.data["pending"]["what"], self.data["pending"]["mode"], "no reply")  # talked over by her next one
            self.data["pending"] = {"at": _now().isoformat(timespec="seconds"), "what": what, "mode": mode}
            self._thread = None
            self._save()

    def replied(self, length: int, mode: str) -> None:
        """She answered the message heard last."""
        self._reply = (mode, length, self._sit)

    def heard(self, text: str, mode: str) -> None:
        """You said or typed something: how did what came before land, and what kind of moment is this one?"""
        text = " ".join(str(text).split())
        if not text:
            return
        with self._lock:
            self._settle()
            if p := self.data["pending"]:
                got = "brushed off" if _BRUSH.match(text) else "warm" if _WARM.search(text) else "answered"
                e = self._add(p["what"], p["mode"], got)
                self.data["pending"] = None
                if got != "brushed off":
                    e["turns"] = 1
                    self._thread = {"event": e, "seen": _now()}
            elif self._reply:
                said_mode, length, sit = self._reply
                got = next((name for name, rx in _SIGNALS if rx.search(text) and not (name == "laughed or warm" and _BRUSH.match(text))),
                           "went on" if (len(text.split()) >= 3 or text.rstrip().endswith("?")) and not _BRUSH.match(text) else "")
                if got == "wrong" and (sit == "debate" or _TASTE.search(text)) and not _FACT.search(text):
                    got = "disagreed"  # a difference of opinion: not a mistake, and no reason to give in
                elif got == "too long" and length < 160:
                    got = "laughed or warm"  # "tl;dr lol" about a three-word answer is a joke, not a complaint
                if got:
                    self._add("reply", said_mode, got, _size(length), sit)
                if self._thread and got not in ("moved on", ""):
                    self._thread["event"]["turns"] = self._thread["event"].get("turns", 1) + 1
                    self._thread["seen"] = _now()
                elif got == "moved on":
                    self._thread = None
            self._reply = ()
            self._sit = situation(text, self._sit)
            self._save()

    def thought(self, result: str) -> None:
        """What a "rethink" came to (curiosity.rethink's answer)."""
        if result.startswith("rethought"):
            with self._lock:
                self._add("reasoning", "", "changed her mind" if "->" in result else "kept her view")
                self._save()

    # -- did her own changes help? ---------------------------------------------------------------------
    def _rates(self, events: list[dict]) -> dict:
        replies = [e for e in events if e["what"] == "reply"]
        starters = [e for e in events if e["what"] not in ("reply", "reasoning") and e["got"] in ("answered", "warm", "brushed off")]
        out = {"replies": len(replies), "starters": len(starters)}
        if replies:
            out["complaints per reply"] = round(sum(e["got"] in _BAD for e in replies) / len(replies), 2)
            out["warm per reply"] = round(sum(e["got"] == "laughed or warm" for e in replies) / len(replies), 2)
            out["kept going per reply"] = round(sum(e["got"] in ("went on", "wanted more", "disagreed") for e in replies) / len(replies), 2)
        if (mind := [e for e in events if e["what"] == "reasoning"]):
            out["gave in"] = round(sum(e["got"] == "changed her mind" for e in mind) / len(mind), 2)
        if starters:
            out["starters taken up"] = round(sum(e["got"] != "brushed off" for e in starters) / len(starters), 2)
        return out

    def mark(self, title: str) -> None:
        """A change to her own code was just applied: remember how things stood, to compare later."""
        cut = (_now() - timedelta(days=_DAYS)).isoformat(timespec="minutes")
        with self._lock:
            before = self._rates([e for e in self.data["events"] if e["at"] >= cut])
            self.data["marks"] = (self.data["marks"] + [{"title": str(title)[:120], "at": _now().isoformat(timespec="minutes"),
                                                         "before": before}])[-20:]
            self._save()

    def verdicts(self) -> list[str]:
        """Changes old enough to judge (5 days, 8 replies since): newly decided verdicts, each given once."""
        out = []
        with self._lock:
            for m in self.data["marks"]:
                if m.get("verdict") or (_now() - datetime.fromisoformat(m["at"])).days < 5:
                    continue
                after = self._rates([e for e in self.data["events"] if e["at"] >= m["at"]])
                if after["replies"] < 8:
                    continue
                parts, b, moved = [], m["before"], {}
                for k, good in (("complaints per reply", -1), ("kept going per reply", 1), ("warm per reply", 1), ("starters taken up", 1)):
                    if k in b and k in after and b.get("replies", 0) + b.get("starters", 0) >= _MIN:
                        d = after[k] - b[k]
                        moved[k] = how = "better" if d * good > 0.05 else "worse" if d * good < -0.05 else "about the same"
                        parts.append(f"{k} {b[k]} -> {after[k]} ({how})")
                if moved.get("warm per reply") == "better" and moved.get("kept going per reply") == "worse":
                    parts.append("more laughs but shorter conversations: that's pleasing, not better")
                if "gave in" in b and "gave in" in after and after["gave in"] - b["gave in"] > 0.2:
                    parts.append(f"you change your mind more often since ({b['gave in']} -> {after['gave in']}): check you're not just agreeing")
                m["verdict"] = "; ".join(parts) or "not enough to compare"
                out.append(f"After your change \"{m['title']}\": {m['verdict']}")
            if out:
                self._save()
        return out

    # -- what it adds up to ----------------------------------------------------------------------------
    def _recent(self, days: int = _DAYS) -> list[dict]:
        cut = (_now() - timedelta(days=days)).isoformat(timespec="minutes")
        with self._lock:
            self._settle()
            return [e for e in self.data["events"] if e["at"] >= cut]

    def counts(self, days: int = _DAYS) -> Counter:
        return Counter((e["what"], e["mode"], e["got"], e.get("size", "")) for e in self._recent(days))

    def _summary(self) -> tuple[list[str], list[str]]:
        ev = self._recent()
        if len(ev) < 5:
            return [], []
        lines, advice = [], []
        # what she brings up: silence doesn't count against it
        by = defaultdict(Counter)
        for e in ev:
            if e["what"] not in ("reply", "reasoning"):
                by[e["what"]][e["got"]] += 1
                if e.get("turns"):
                    by[e["what"]]["turns"] += e["turns"]
        for what, c in sorted(by.items()):
            took, flat = c["answered"] + c["warm"], c["brushed off"]
            if took + flat == 0:
                continue
            deep = f", {c['turns'] / took:.1f} turns on average" if took else ""
            lines.append(f"{what}s: taken up {took}, brushed off {flat}" + (f", no reply {c['no reply']} (that's neutral)" if c["no reply"] else "") + deep)
            rate = (took + 1) / (took + flat + 2)
            if took + flat >= 4 and rate < 0.4:
                advice.append(f"your {what}s mostly get brushed off lately: fewer, and only ones with a real hook")
            elif took >= _MIN and c["turns"] / took >= 3:
                advice.append(f"your {what}s start real conversations: they're worth making")
        # replies, by the kind of moment
        sits = defaultdict(Counter)
        written = Counter()
        for e in ev:
            if e["what"] == "reply":
                s = e.get("sit") or "chat"
                sits[s][e["got"]] += 1
                sits[s][f"size:{e.get('size')}:{e['got']}"] += 1
                written[s] += e["mode"] == "written"
        for s, c in sorted(sits.items(), key=lambda x: -sum(v for k, v in x[1].items() if not k.startswith("size:"))):
            n = sum(v for k, v in c.items() if not k.startswith("size:"))
            shown = [f"{g} {c[g]}" for g in ("went on", "laughed or warm", "wanted more", "disagreed", "too long", "wrong tone", "moved on",
                                             "repeated yourself", "wrong", "sounded generic") if c[g]]
            where = " (mostly in writing)" if written[s] >= 0.8 * n else " (mostly out loud)" if written[s] <= 0.2 * n else ""
            lines.append(f"when {SITUATIONS.get(s, s)}{where}: " + ", ".join(shown))
            when = SITUATIONS.get(s, s)
            if c["wrong tone"]:  # one is enough here: a joke at the wrong moment is the costly mistake
                advice.append(f"when {when}, a joke landed wrong {c['wrong tone']} time(s): be straight first, and only play once they do")
            if n < _MIN:
                continue
            if c["too long"] >= 2 and c["too long"] / n >= 0.3:
                short = c["size:short:too long"] >= c["too long"] / 2
                advice.append(f"when {when}, keep it short: answers got \"too long\" {c['too long']} of {n} times"
                              + (", even short ones: give the bare answer" if short else ""))
            elif c["wanted more"] >= 2:
                advice.append(f"when {when}, go deeper: they asked for more {c['wanted more']} times")
            elif s == "detail" and c["size:long:went on"] + c["size:long:laughed or warm"] >= 2 and not c["too long"]:
                advice.append(f"when {when}, depth is welcome: long answers kept the conversation going")
            if s == "banter" and c["laughed or warm"] >= 2 and not c["wrong tone"]:
                advice.append("when they're joking around, your teasing lands: keep it, but don't reuse the same bit")
            if s == "debate":
                if c["moved on"] >= 2 and c["moved on"] >= c["went on"]:
                    advice.append("in debates they often want to move on: make your point once, keep your view, then let it go")
                elif c["went on"] + c["disagreed"] >= _MIN:
                    advice.append("they enjoy arguing a point out with you: don't fold early")
        if (rep := sum(c["repeated yourself"] for c in sits.values())) >= 2:
            advice.append("you've repeated yourself: check what you've said before using a callback or a fact again")
        if (wrong := sum(c["wrong"] for c in sits.values())) >= 2:
            advice.append("you've been wrong more than once: say how sure you are, and check before stating facts")
        if sum(c["sounded generic"] for c in sits.values()):
            advice.append("you sounded generic or formal: be yourself, plainer and quicker")
        mind = Counter(e["got"] for e in ev if e["what"] == "reasoning")
        if mind:
            lines.append("your reasoning in talks: " + ", ".join(f"{g} {n}" for g, n in mind.items()))
        return lines, advice

    def prompt(self) -> str:
        """For her instructions: what's landed, and what to make of it. Empty until there's enough to say."""
        lines, advice = self._summary()
        if not lines:
            return ""
        return (f"\n\n# How your talk has landed (counted on this PC, last {_DAYS} days; the kind of moment is a guess from their words)\n"
                + "\n".join(f"- {x}" for x in lines)
                + ("\n" + "\n".join(f"- So: {x}" for x in advice) if advice else "")
                + "\n- These are observations, not orders. Keep your own style, your opinions and your surprises; adapt how, not who. "
                  "Don't turn a pattern into a routine, and never assume how they feel from this: read the moment you're in. "
                  "Moments change mid-conversation; follow the one you're in now. Don't mention this list. "
                  "Being disagreed with isn't being wrong: give in to evidence, not to pushback.")

    def lessons(self) -> list[str]:
        """For a self-improvement session: measured weaknesses and verdicts on earlier changes (counts only, nothing anyone said)."""
        lines, advice = self._summary()
        with self._lock:
            judged = [f"After your change \"{m['title']}\": {m['verdict']}" for m in self.data["marks"][-5:] if m.get("verdict")]
        return [f"Measured over {_DAYS} days: {x}" for x in lines + advice] + judged
