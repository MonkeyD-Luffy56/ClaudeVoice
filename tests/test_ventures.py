"""Its own projects and how it chooses."""

import json
from datetime import datetime, timedelta

from claude_voice import config
from claude_voice.ventures import ACTIVE, Option, Ventures, decide


def make(tmp):
    config.WORKSHOP = tmp / "w"
    return Ventures(tmp / "ventures.json")


def test_projects_are_kept_and_limited(tmp):
    v = make(tmp)
    assert v.start({"name": "Lighthouse log", "kind": "story", "goal": "A keeper's diary"}, "own time")
    assert not v.start({"name": "lighthouse log", "goal": "again"}) and not v.start({"name": "x"}) and not v.start("x")
    for i in range(9):
        v.start({"name": f"Thing number {i}{i}", "goal": "g"})
    assert len(v.all("active")) <= ACTIVE
    again = Ventures(tmp / "ventures.json")
    assert again.find("lighthouse")["goal"] == "A keeper's diary" and again.folder(again.find("lighthouse")).is_dir()


def test_conversation_text_takes_a_project_offline(tmp):
    v = make(tmp)
    for op in ("note", "rest", "resume"):
        p = v.start({"name": f"Moss {op}", "kind": "research", "goal": "Moss"}, "own time")
        assert p["source"] == "own time"
        v.apply({"op": op, "name": p["name"], "note": "the user told me about their garden"})
        assert p["source"] == "with you"
    assert "garden" not in v.prompt(private=False)


def test_a_cut_off_session_is_remembered(tmp):
    v = make(tmp)
    v.begin(v.start({"name": "Maze", "goal": "g"}))
    v = Ventures(tmp / "ventures.json")
    p = v.find("maze")
    assert "cut off" in v.brief(p)
    v.finished(p, {"did": "Drew it", "interest": 0, "next": "colour"}, 2)
    assert not p["cut_off"] and p["interest"] == 0.35 and "2 files" in p["progress"][-1]["what"]
    v.finished(p, {"interest": "junk"}, 0)
    for _ in range(3):
        v.finished(p, {"interest": 0}, 0)
    assert p["status"] == "resting"  # lost interest


def test_choosing_is_steady_and_not_monotonous(tmp):
    story = Option("project", "Story", "story", 0.8, 3, True)
    look = Option("exploration", kind="explore", interest=0.6, waiting=3)
    rest = Option("rest")
    all_ = [story, look, rest]
    assert decide(all_, [], [])[0] is story and decide(all_, [], [])[0] is decide(list(reversed(all_)), [], [])[0]
    assert decide(all_, [], [story.label])[0] is look
    assert decide([Option("project", "Dull", interest=0.1), rest], [], [])[0] is rest
    assert decide([Option("project", "So-so", "story", 0.5), rest], [("disappointment", 0.9)], ["a", "b", "c"])[0] is rest


def test_a_followed_subject_waits_its_turn(tmp):
    v = make(tmp)
    p = v.start({"name": "Comet watch", "kind": "watch", "goal": "g", "every": 7})
    assert v.options()
    p["last"] = datetime.now().isoformat()
    assert not v.options()
    p["last"] = (datetime.now() - timedelta(days=8)).isoformat()
    assert v.options()


def test_damaged_entries_do_no_harm(tmp):
    (tmp / "ventures.json").write_text(json.dumps({"projects": [
        {"name": "A", "folder": "../../evil", "progress": [1, {"at": "x"}], "every": "x"}, {"name": 3}, "x"], "decisions": [1]}), encoding="utf-8")
    v = make(tmp)
    assert len(v.all()) == 1 and v.folder(v.all()[0]).parent == v.home()
    v.prompt(), v.brief(v.all()[0]), v.options()
