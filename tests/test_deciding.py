"""When it speaks up, what it notices, and the planner."""

from datetime import datetime, timedelta

from claude_voice.planner import Planner
from claude_voice.routine import Day, State, choose


def test_choose(tmp):
    assert choose(State(since_talk=0)) == "" and choose(State(reminder=True)) == "reminder"
    for busy in ({"presenting": True}, {"free": False}):
        assert choose(State(share=True, **busy)) == ""
    for closed in ({"quiet": True}, {"meeting": True}, {"engrossed": True}, {"starts": False}, {"here": False}):
        assert choose(State(share=True, since_talk=9e9, **closed)) == ""
    assert choose(State(since_talk=0, own_time="project")) == "project"


def test_day(tmp):
    d = Day()
    for t in range(0, 3600, 10):
        d.look("code", True, t)
    assert d.now == "coding" and "coding for about 60 min" in d.line(3600)
    d.look("video", True, 3610)
    assert d.now == "coding"  # a glance at a video isn't a change
    for t in range(3620, 5000, 10):
        d.look("video", True, t)
    assert "watching a video" in d.line(5000) and "coding (60 min)" in d.line(5000)
    for t in range(5000, 5300, 10):
        d.look("video", False, t)
    assert d.line(5300) == ""  # nobody there


def test_planner(tmp):
    p = Planner(tmp / "plans.json")
    due = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="minutes")
    assert p.apply([{"op": "add", "text": "Water the plants", "due": due}]) == 1
    assert p.due()["text"] == "Water the plants"
    p.reminded(p.due())
    assert Planner(tmp / "plans.json").due() is None


def test_planner_prefers_the_exact_task(tmp):
    p = Planner(tmp / "plans.json")
    p.apply([{"op": "add", "text": "Call mum about dinner"}, {"op": "add", "text": "Call mum"}])
    p.apply([{"op": "done", "match": "call mum"}])
    assert [i["text"] for i in p.open()] == ["Call mum about dinner"]


def test_planner_adds_the_same_task_once(tmp):
    p = Planner(tmp / "plans.json")
    p.apply([{"op": "add", "text": "Buy milk and eggs"}, {"op": "add", "text": "Buy milk"}])
    p.apply([{"op": "add", "text": "buy milk", "due": "2030-01-02"}])
    assert [i["text"] for i in p.open()] == ["Buy milk and eggs", "Buy milk"]
    assert p.open()[1]["due"] == "2030-01-02T09:00"
    p.apply([{"op": "drop", "match": "eggs"}])  # part of the text still finds it
    assert [i["text"] for i in p.open()] == ["Buy milk"]
