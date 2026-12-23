"""Her questions: chosen locally, remembered between sessions, never repeated, and brought up with some manners."""

import json
import time
from datetime import datetime, timedelta

from claude_voice import curiosity
from claude_voice.curiosity import Curiosity
from claude_voice.identity import Identity
from claude_voice.routine import State, choose


def _ago(**kw):
    return (datetime.now() - timedelta(**kw)).isoformat(timespec="seconds")


def test_takes_over_the_old_list_once(tmp):
    me = Identity(tmp / "identity.json")
    me.data["development"]["to_explore"] = [{"text": "How long a slime mould's trail stays readable", "why": "Never found out."}]
    c = Curiosity(tmp / "curiosity.json")
    c.adopt(me, ["The trap that doesnt beat the slime mould", "Tides"])
    assert [i["question"] for i in c.items] == ["How long a slime mould's trail stays readable"]
    assert c.items[0]["notes"] == ["The trap that doesnt beat the slime mould"] and "to_explore" not in me.data["development"]
    again = Curiosity(tmp / "curiosity.json")
    again.adopt(Identity(tmp / "identity.json"), [])
    assert len(again.items) == 1
    fresh = Curiosity(tmp / "new.json")
    fresh.adopt(Identity(tmp / "other.json"), [])
    assert len(fresh.items) == 3


def test_the_same_question_is_kept_once(tmp):
    c = Curiosity(tmp / "c.json")
    assert c.add({"question": "Why do cats purr when they are hurt?", "interest": 0.5})
    assert c.add({"question": "Why do cats purr when they are hurt"}) is None and len(c.items) == 1
    assert c.items[0]["interest"] == 0.55  # it keeps coming back
    for bad in (None, 3, {}, {"question": ""}, {"question": ["x"]}, {"question": "my password is hunter2"}):
        assert c.add(bad) is None


def test_an_investigation_goes_on_where_it_stopped(tmp):
    c = Curiosity(tmp / "c.json")
    it = c.add({"question": "Why do cats purr when they are hurt?", "subject": "cats", "interest": 0.8})
    c.begin(it)
    assert Curiosity(tmp / "c.json").items[0]["cut_off"]  # the app stopped in the middle
    new = c.finished(it, {"findings": [{"text": "Purring sits between 25 and 150 hertz", "sure": "established"}, {"text": "It heals bones", "sure": "guess"}],
                          "rejected": [{"text": "Only happy cats purr", "why": "Injured ones do too"}], "open": ["Does it heal anything?"],
                          "next": "Look for a controlled study", "status": "open", "interest": 0.9, "surprise": 0.7,
                          "questions": [{"question": "Which other animals purr?", "subject": "cats"}]}, "Purring")
    assert new == 3 and len(c.items) == 2 and c.pick()["question"] == "Which other animals purr?"  # not the same one at once
    it = (c := Curiosity(tmp / "c.json")).items[0]
    brief = c.brief(it)
    for part in ("25 and 150", "Only happy cats purr", "Does it heal", "controlled study", "Which other animals"):
        assert part in brief, part
    assert "cut off" not in brief
    it["after"] = _ago(hours=1)
    assert c.pick() is it  # unfinished business pulls harder than something new
    assert c.finished(it, {"findings": [{"text": "No study shows purring heals bones", "corrects": "It heals bones"},
                                        {"text": "Purring sits between 25 and 150 hertz"}], "status": "answered"}, "Purring") == 1
    assert [k["text"] for k in it["known"]] == ["Purring sits between 25 and 150 hertz", "No study shows purring heals bones"]
    assert any(r["text"] == "It heals bones" for r in it["rejected"]) and it["notes"] == ["Purring"]
    it["after"] = ""
    assert c.pick() is not it  # settled


def test_gives_up_for_a_while(tmp):
    c = Curiosity(tmp / "c.json")
    it = c.add("Where do eels go?")
    for _ in range(3):
        assert it["status"] == "open"
        c.failed(it)
    assert it["status"] == "resting" and c.pick() is None and c.pick(eager=True) is it
    dry = c.add("Who named the wind?")
    for _ in range(2):
        c.finished(dry, {"findings": [], "status": "open"}, "Wind")
    assert dry["status"] == "resting"


def test_interest_grows_where_it_pays_off(tmp):
    c = Curiosity(tmp / "c.json")
    a, b = c.add({"question": "Why are maps wrong?", "subject": "maps"}), c.add({"question": "Why is sand loud?", "subject": "sand"})
    c.finished(a, {"findings": ["Projection"], "surprise": 0.9, "interest": 0.9, "status": "answered"}, "Maps")
    c.finished(b, {"findings": ["Friction"], "surprise": 0.0, "interest": 0.1, "status": "answered"}, "Sand")
    m, s = c.add({"question": "Which island never existed?", "subject": "maps"}), c.add({"question": "Can glass sing?", "subject": "sand"})
    assert c.pull(m) > c.pull(s) and c.pick() is m


def test_private_things_stay_here(tmp):
    c = Curiosity(tmp / "c.json", lambda: ["Rohan"])
    for q in ("Why does Rohan like trains?", "What would the user enjoy?", "Who owns someone@example.com?", r"What is in C:\Users\x?"):
        assert c.private(c.add(q)), q
    assert c.pick() is None and c.pick(eager=True) is None
    open_one = c.add("Why do people like trains?")
    assert c.pick() is open_one and "Rohan" not in c.brief(open_one)


def test_recalls_only_what_it_looked_into(tmp):
    c = Curiosity(tmp / "c.json")
    it = c.add({"question": "How does a slime mould remember its trail?", "subject": "slime moulds"})
    assert c.recall("tell me about the slime mould") == ("", "")
    c.finished(it, {"findings": ["It avoids its own slime"], "open": ["For how long?"]}, "Slime")
    about, known = c.recall("what about that slime mould thing")
    assert "avoids its own slime" in known and "For how long?" in known and "It avoids" in c.prompt()[:0] + known
    assert c.recall("what about that slime mould thing", [about]) == ("", "") and c.recall("open the mail") == ("", "")
    assert "slime mould" in c.summary() and "avoids its own slime" in c.page()


def test_manners(tmp):
    c = Curiosity(tmp / "c.json")
    item, first = {"text": "Eels!"}, c.gap
    c.told(item)
    assert c.heard("wait, really? how?") is None and c.gap < first  # you joined in
    c.told(item)
    assert c.heard("not now, I'm working") == ("later", item) and c.gap > first
    assert c.heard("not now") is None  # only right after it said something
    wide = c.gap
    c.told(item)
    c._told = (time.monotonic() - 200, item)
    c.passed()
    assert c.gap > wide and not c._told  # you let it pass
    for _ in range(9):
        c.told(item)
        c.heard("not interested")
    assert c.gap == 480 * 60


def test_when_to_bring_it_up(tmp):
    calm = dict(share=True, since_talk=2000, since_share=3000)
    assert choose(State(**calm)) == "share"
    assert choose(State(**{**calm, "deep": True})) == "note"  # written into the chat, without a sound
    for wrong in ({"serious": True}, {"share_gap": 9000}, {"since_talk": 100}, {"meeting": True}, {"quiet": True}, {"engrossed": True}):
        assert choose(State(**{**calm, **wrong})) == "", wrong
    assert choose(State(**{**calm, "deep": True}, reminder=True)) == "reminder"


def test_survives_a_broken_file(tmp):
    p = tmp / "c.json"
    p.write_text("{oops", encoding="utf-8")
    assert Curiosity(p).items == [] and p.with_suffix(".bad.json").exists()
    p.write_text(json.dumps({"items": [3, {"question": "Fine?", "known": "x", "interest": "y"}], "subjects": [], "sharing": {"gap": "z"}}), encoding="utf-8")
    c = Curiosity(p)
    assert len(c.items) == 1 and c.gap == 2700 and c.pick() and c.page() and c.brief(c.items[0])


def test_choosing_is_quick(tmp):
    c = Curiosity(tmp / "c.json")
    for n in range(80):
        c.add({"question": f"What is thing{'abcdefghij'[n // 10]}{'abcdefghij'[n % 10]} really?", "interest": 0.5})
    assert len(c.items) == curiosity._MOST
    t = time.perf_counter()
    c.pick()
    assert time.perf_counter() - t < 0.1


def test_a_share_brought_up_does_not_break_the_next_message(tmp):
    """She shared a note from her own time ({"text": ...}, not a question); the next thing said used to crash recall()."""
    c = Curiosity(tmp / "c.json")
    c.told({"at": "2026-12-23T10:26", "text": "A horse was a cow and a half.", "weight": 1.0})
    assert c.recall("what did you say about horses and cows") == ("", "")
    assert c.heard("not now") == ("later", {"at": "2026-12-23T10:26", "text": "A horse was a cow and a half.", "weight": 1.0})
    it = c.add({"question": "Why do old units mix animals and cows?", "subject": "units"}, "own time")
    c.told(it)
    assert c.recall("anything at all")[0] == it["question"]  # its own question still counts as just raised
