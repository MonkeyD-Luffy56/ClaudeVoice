"""Her own mind over days: what you share, moods that differ, opinions that don't bend to please, links across subjects."""

import json
from datetime import date, datetime, timedelta
from unittest import mock

from claude_voice import heart as H
from claude_voice.curiosity import Curiosity
from claude_voice.heart import Heart
from claude_voice.identity import Identity
from claude_voice.together import Together


def _on(day: str):
    real = datetime

    class Fake(real):
        @classmethod
        def now(cls, tz=None):
            return real.fromisoformat(day + "T15:00")
    return mock.patch("claude_voice.together.datetime", Fake)


def test_topics_that_keep_coming_back_and_running_jokes(tmp):
    t = Together(tmp / "t.json")
    for i, day in enumerate(("2026-12-01", "2026-12-03", "2026-12-03")):
        with _on(day):
            t.take({"topic": "the resize bug" if i != 2 else "The resize bug.", "joke": "the scarecrow award" if i == 0 else ""})
    assert t.recurring() == [] and t.running() == []  # two days only, and the joke once
    with _on("2026-12-09"):
        t.take({"topic": "the resize bug", "joke": "The scarecrow award"})
        assert t.recurring() == ["the resize bug"] and t.running() == ["the scarecrow award"]
        t.take({"topic": "chai"})
    with _on("2026-12-11"):
        again = Together(tmp / "t.json")
        assert again.last_time() == "chai (2 days ago)"
        text = again.context()
        assert "chai (2 days ago)" in text and "the resize bug" in text and "scarecrow" in text
        back = again.callback()
        assert "scarecrow" in back or "resize" in back
    with _on("2027-02-01"):
        assert t.recurring() == []  # a month without it
    t.take({"topic": "my api key is 1234"})
    assert not any("api key" in x for x in t.data["topics"])
    assert Together(tmp / "none.json").context() == ""


def test_energy_and_mood_differ_from_day_to_day(tmp):
    h = Heart(tmp / "h.json")
    days = set()
    for d in range(10):
        with mock.patch.object(H, "date") as fake:
            fake.today.return_value = date(2026, 12, 1) + timedelta(days=d)
            days.add(h.energy(0.9, hour=15))
            h.data.pop("today", None)
            first = h.temper()
            assert h.temper() == first  # kept for the day
    assert len(days) > 5 and all(0.2 <= e <= 1.2 for e in days)
    assert h.energy(0.9, hour=3) < h.energy(0.9, hour=15)
    calm = h.energy(0.9, hour=15)
    h.feel("sadness", 0.5, "x")
    assert h.energy(0.9, hour=15) < calm
    assert "mood" in h.today() and "Today you're" in h.prompt()
    assert set(h.leaning()) >= set(H.TEMPERS[h.temper()])


def test_taste_does_not_bend_just_to_please(tmp):
    me = Identity(tmp / "i.json")
    old = me.data["preferences"]["dislikes"][1]["text"] if isinstance(me.data["preferences"]["dislikes"][1], dict) else me.data["preferences"]["dislikes"][1]
    assert not me.apply([{"section": "dislikes", "text": "", "replaces": old, "why": "The user likes them a lot"}])
    assert not me.apply([{"section": "likes", "text": "Glossy chrome", "why": "the user wants me to like it"}])
    assert me.apply([{"section": "likes", "text": "Glossy chrome on old radios", "why": "They showed me some and they've grown on me"}]) == 1
    assert me.apply([{"section": "dislikes", "text": "", "replaces": old, "why": "after weeks of his examples I tested it and found I was wrong"}]) == 1
    assert me.apply([{"section": "moments", "text": "Laughed about the scarecrow", "why": "he said it was funny"}]) == 1  # not taste


def test_links_across_subjects_and_what_is_on_its_mind(tmp):
    c = Curiosity(tmp / "c.json")
    eels = c.add({"question": "Why do eels migrate so far?", "subject": "eels"})
    c.finished(eels, {"findings": [{"text": "They navigate by the magnetic field", "sure": "likely"}], "hypothesis": "Magnetic maps",
                      "connection": "Eels and pigeons may share a magnetic sense"}, "Eels")
    sound = c.add({"question": "Why do some sounds feel big?", "subject": "sound"})
    c.finished(sound, {"findings": [{"text": "Formants, not pitch", "sure": "likely"}],
                       "rejected": [{"text": "Loudness alone", "why": "quiet sounds can feel big"}]}, "Sound")
    tides = c.add({"question": "Why do tides lag the moon?", "subject": "tides"})
    brief = c.brief(tides)
    assert "unrelated subjects" in brief and "magnetic field" in brief and "Formants" in brief
    mind = dict((t, w) for w, t in c.mind())
    assert any("connection" in t and "pigeons" in t for t in mind) and any("give up" in t and "Loudness" in t for t in mind)
    assert max(mind, key=mind.get).startswith("a connection")
    json.loads((tmp / "c.json").read_text(encoding="utf-8"))
