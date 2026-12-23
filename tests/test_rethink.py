"""Conversations move its thinking: a view, a changed hypothesis or a correction stays with the question and comes back next time."""

from claude_voice.curiosity import Curiosity


def _one(tmp):
    c = Curiosity(tmp / "c.json")
    it = c.add({"question": "Why do some sounds feel bigger than they are?", "subject": "sound"})
    c.finished(it, {"findings": [{"text": "Loudness makes a sound feel big", "sure": "likely"}], "hypothesis": "It's mostly loudness"}, "Big sounds")
    return c, it


def test_a_real_argument_changes_its_mind_and_is_remembered(tmp):
    c, it = _one(tmp)
    out = c.rethink({"question": it["question"], "their_view": "a whisper in a cathedral sounds huge",
                     "hypothesis": "Space and low formants matter more than loudness", "because": "their cathedral example shows quiet can feel huge",
                     "finding": {"text": "Reverberation makes quiet sounds feel large", "corrects": "Loudness makes a sound feel big"}})
    assert "->" in out
    again = Curiosity(tmp / "c.json").find(it["question"])
    assert again["hypothesis"].startswith("Space") and again["known"][-1]["sure"] == "guess"
    assert any("Loudness" in r["text"] for r in again["rejected"]) and not any("Loudness" in k["text"] for k in again["known"])
    talk = again["talks"][-1]
    assert talk["was"] == "It's mostly loudness" and "cathedral" in talk["they"]
    q, known = Curiosity(tmp / "c.json").recall("so about big sounds and why they feel bigger")
    assert q == it["question"] and "earlier talks" in known and "you moved from" in known and "cathedral" in known
    assert any("since you last talked" in t for _, t in Curiosity(tmp / "c.json").mind())


def test_insisting_isnt_a_reason(tmp):
    c, it = _one(tmp)
    c.rethink({"question": it["question"], "their_view": "it's just volume", "hypothesis": "It's only volume",
               "because": "the user insists it's volume"})
    again = Curiosity(tmp / "c.json").find(it["question"])
    assert again["hypothesis"] == "It's mostly loudness" and again["talks"][-1]["they"] == "it's just volume"


def test_the_question_it_just_asked_is_what_your_answer_is_about(tmp):
    c, it = _one(tmp)
    c.asked(it)
    q, known = c.recall("honestly I think it's the echo")  # no words in common with the question
    assert q == it["question"] and known.startswith("You just brought this up yourself")
    assert c.recall("honestly I think it's the echo") == ("", "")  # only once


def test_odd_input_does_nothing(tmp):
    c, it = _one(tmp)
    assert c.rethink(None) == "no such question" and c.rethink({"question": "something else entirely"}) == "no such question"
    c.rethink({"question": it["question"], "their_view": "my password is hunter2"})
    assert "hunter2" not in (tmp / "c.json").read_text(encoding="utf-8")
