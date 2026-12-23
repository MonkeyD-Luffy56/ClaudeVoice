"""Her initiative and her goodbyes: local, polite about timing, and never in the user's way."""

import re

from claude_voice import config, persona, selfwork
from claude_voice.curiosity import Curiosity
from claude_voice.routine import State, choose, quiet_now

_GUILT = re.compile(r"\b(lonely|abandon|hurt me|don't leave|you'll regret|need you|how could you|alone)\b", re.I)


def test_goodbyes_protest_but_never_guilt(tmp):
    for _ in range(200):
        for hour in (2, 14):
            line = persona.farewell("slime moulds", hour)
            assert line and not _GUILT.search(line) and "?" not in line.rstrip()[-1:]  # never ends on a question to answer
    assert persona.farewell("x", 14, soft=True) in persona._BYE_SOFT


def test_no_fixed_quiet_hours_but_nights_are_gentler(tmp):
    assert config.QUIET_HOURS is None and not quiet_now(3)
    asking = dict(ask=True, since_share=4000, since_talk=1300)
    assert choose(State(hour=15, **asking)) == "ask"
    assert choose(State(hour=2, **asking)) == ""  # at night it waits longer before speaking up
    assert choose(State(hour=2, ask=True, since_share=4000, since_talk=2500)) == "ask"
    assert choose(State(hour=2, since_talk=9999)) == ""  # no Claude conversation starters at night
    assert choose(State(hour=15, since_talk=9999)) == "start"
    for held in (dict(quiet=True), dict(meeting=True), dict(engrossed=True), dict(here=False), dict(starts=False), dict(presenting=True)):
        assert choose(State(hour=15, ask=True, since_share=9e9, since_talk=9e9, **held)) != "ask"
    assert choose(State(hour=2, reminder=True, quiet=True)) == "reminder"  # what you asked for still comes


def test_asks_your_opinion_on_its_own_questions_once_in_a_while(tmp):
    c = Curiosity(tmp / "c.json")
    new = c.add({"question": "Do eels dream?", "subject": "eels"})
    assert c.to_ask() is None  # not thought about yet
    new["hypothesis"] = "No, but they rest"
    it = c.to_ask()
    assert it is new and persona.ask(it).endswith("Do eels dream?")
    c.asked(it)
    assert c.to_ask() is None and Curiosity(tmp / "c.json").to_ask() is None  # not again for two weeks, even after a restart
    assert c.top_subject() == "eels"
    assert "What's your take" in persona.ask({"question": "Units worth reviving"}) or "units worth reviving" in persona.ask({"question": "Units worth reviving"})


def test_only_small_changes_to_its_looks_are_its_own_call(tmp):
    old_root, old_workshop, old_setting, old_file = config.ROOT, config.WORKSHOP, config.setting, config.PROPOSAL_FILE
    try:
        config.ROOT, config.WORKSHOP, config.PROPOSAL_FILE = tmp, tmp / "workshop", tmp / "proposal.json"
        (tmp / "claude_voice").mkdir()
        for name in ("rig", "main", "planner"):
            (tmp / "claude_voice" / f"{name}.py").write_text("x = 1\n" * 20, encoding="utf-8")
        config.setting = lambda key, default=None: default
        small = {"claude_voice/rig.py": "x = 2\n" + "x = 1\n" * 19, "tests/test_rig.py": "def test_x():\n    pass\n"}
        assert selfwork.safe({"files": small})
        assert not selfwork.safe({"files": {"tests/test_rig.py": "pass\n"}})  # tests alone aren't an upgrade
        assert not selfwork.safe({"files": {"claude_voice/main.py": "x = 2\n"}})
        assert selfwork.safe({"files": {"claude_voice/planner.py": "x = 2\n" + "x = 1\n" * 19}})  # its own code, small
        (tmp / "tests").mkdir(exist_ok=True)
        (tmp / "tests" / "test_rig.py").write_text("def test_x():\n    assert 1\n", encoding="utf-8")
        assert not selfwork.safe({"files": {**small, "tests/test_rig.py": "def test_x():\n    pass\n"}})  # a test weakened
        assert not selfwork.safe({"files": {"claude_voice/rig.py": "y = 0\n" * 200}})  # too much at once
        assert not selfwork.safe(None)
        config.setting = lambda key, default=None: False if key == "self_upgrades" else default
        assert not selfwork.safe({"files": small})  # the menu switch is off
        selfwork.history("proposed", "Smoother blink", "It snapped shut.")
        selfwork.decline("Smoother blink")
        text = (tmp / "workshop" / "Development history.md").read_text(encoding="utf-8")
        assert "**proposed**: Smoother blink. It snapped shut." in text and "**declined by the user**: Smoother blink" in text
    finally:
        config.ROOT, config.WORKSHOP, config.setting, config.PROPOSAL_FILE = old_root, old_workshop, old_setting, old_file
