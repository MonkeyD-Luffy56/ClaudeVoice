"""How her talk lands is counted locally, by the kind of moment, turned into advice for her and into measured lessons,
and her own changes are checked against what happened after them."""

from datetime import datetime, timedelta

from claude_voice import outcomes as O


def _talk(o, pairs, mode="written"):
    """pairs: (your message, length of her reply)"""
    for text, length in pairs:
        o.heard(text, mode)
        o.replied(length, mode)


def test_what_she_brings_up_is_followed_and_silence_is_neutral(tmp):
    o = O.Outcomes(tmp / "o.json")
    o.raised("opening", "written")
    o.heard("haha yes, the kazoo again", "written")
    o.raised("share", "voice")
    o.heard("not now", "voice")
    o.raised("share", "voice")
    o.raised("share", "written")  # she talked over her own unanswered one
    o.heard("why would eels do that though", "written")
    got = [(e["what"], e["got"]) for e in O.Outcomes(tmp / "o.json").data["events"]]
    assert got == [("opening", "warm"), ("share", "brushed off"), ("share", "no reply"), ("share", "answered")]
    assert "eels" not in (tmp / "o.json").read_text(encoding="utf-8")  # labels only, never what was said
    o2 = O.Outcomes(tmp / "o2.json")
    for _ in range(6):
        o2.raised("share", "voice")
        o2.data["pending"]["at"] = (datetime.now() - timedelta(minutes=20)).isoformat(timespec="seconds")
    o2.heard("open spotify", "voice")
    assert "brushed off" not in o2.prompt()  # six unanswered shares say nothing bad about them
    assert "fall flat" not in o2.prompt() and "brushed off lately" not in o2.prompt()


def test_the_kind_of_moment(tmp):
    s = O.situation
    assert s("explain how noise cancelling works, in detail") == "detail"
    assert s("quick, what's the capital of peru") == "quick" and s("what time is it?") == "quick"
    assert s("lol you're such a nerd") == "banter"
    assert s("I think you're wrong about the moon") == "debate"
    assert s("my grandfather's in the hospital and I can't focus") == "support"
    assert s("I made pasta today") == "chat"


def test_long_is_fine_for_detail_but_not_for_quick_questions(tmp):
    o = O.Outcomes(tmp / "o.json")
    _talk(o, [("explain how tides work in detail", 1500), ("why does the moon do that though", 1400),
              ("how does the sun come into it", 1300), ("quick, how far is the moon?", 900), ("too long. quick, how big is it?", 800),
              ("too long again. quick, how old is it?", 700), ("ugh, tl;dr", 120), ("ok", 0)])
    text = o.prompt()
    assert "when they ask for an explanation" in text and "depth is welcome" in text
    assert "when they want a quick answer" in text and "keep it short" in text
    assert "observations, not orders" in text and "never assume how they feel" in text


def test_jokes_debates_and_hard_times(tmp):
    o = O.Outcomes(tmp / "o.json")
    _talk(o, [("lol you're such a nerd", 200), ("haha fair", 200), ("lmao you're a menace", 150), ("hahaha ok you win this one", 100),
              ("I think you're wrong, glass is a liquid", 300), ("let's drop it", 200), ("I don't buy that pyramids were slaves", 300),
              ("agree to disagree", 200), ("I reckon cats are smarter than dogs", 200), ("forget it", 100),
              ("my dog died this morning", 200), ("not funny, I'm serious", 200), ("thanks", 100)])
    text = o.prompt()
    assert "your teasing lands" in text
    assert "make your point once, keep your view, then let it go" in text
    assert "a joke landed wrong" in text and "they seem to be having a hard time" in text


def test_a_handful_isnt_a_pattern(tmp):
    o = O.Outcomes(tmp / "o.json")
    _talk(o, [("quick, what's 2+2?", 900), ("too long", 100), ("explain gravity", 300), ("cool, and why do apples fall", 300),
              ("how do magnets work", 300), ("nice", 0)])
    assert "keep it short" not in o.prompt()  # one complaint about one quick answer


def test_starters_that_lead_somewhere(tmp):
    o = O.Outcomes(tmp / "o.json")
    for _ in range(3):
        o.raised("question for their view", "written")
        _talk(o, [("hmm, I think it's the echo actually", 300), ("no but listen, cathedrals are huge", 300),
                  ("ok and what about caves then", 300), ("fair enough", 0)])
    assert "start real conversations" in o.prompt()


def test_her_changes_are_judged_by_what_happened_after(tmp):
    o = O.Outcomes(tmp / "o.json")
    _talk(o, [("quick, what's the time in tokyo?", 900), ("too long", 900), ("way too long", 900), ("tl;dr", 900), ("ok", 0)])
    o.mark("Shorter answers to quick questions")
    o.data["marks"][-1]["at"] = (datetime.now() - timedelta(days=6)).isoformat(timespec="minutes")
    assert o.verdicts() == [] or "not enough" in o.verdicts()[0]  # too little since
    o.data["marks"][-1].pop("verdict", None)
    _talk(o, [("quick, what's the weather like there?", 120)] + [("nice, and what about osaka then", 120)] * 9 + [("cool", 0)])
    got = o.verdicts()
    assert len(got) == 1 and "complaints per reply" in got[0] and "better" in got[0]
    assert o.verdicts() == [] and any("After your change" in x for x in o.lessons())


def test_reasoning_and_a_broken_file(tmp):
    o = O.Outcomes(tmp / "o.json")
    for r in ("rethought: Why sounds feel big -> echo", "rethought: Why sounds feel big (view noted)", "no such question"):
        o.thought(r)
    _talk(o, [("hello there friend", 100), ("what's new with you", 100), ("tell me something odd", 100), ("go on then", 100), ("ok", 0)])
    assert "changed her mind 1" in o.prompt() and "kept her view 1" in o.prompt()
    (tmp / "b.json").write_text("{nope", encoding="utf-8")
    assert O.Outcomes(tmp / "b.json").prompt() == ""


def _sits_and_events(tmp, msgs):
    o = O.Outcomes(tmp / f"s{len(list(tmp.glob('s*.json')))}.json")  # a fresh file each time
    sits = []
    for text, length in msgs:
        o.heard(text, "written")
        sits.append(o._sit)
        o.replied(length, "written")
    return sits, [(e.get("sit"), e["got"]) for e in o.data["events"]]


def test_the_moment_changes_mid_conversation(tmp):
    sits, _ = _sits_and_events(tmp, [("lol you're such a nerd", 120), ("haha ok but actually my exam is tomorrow and I'm freaking out", 300),
                                     ("yeah. I just feel like I'll fail", 250), ("lol thanks, that helps", 80)])
    assert sits == ["banter", "support", "support", "banter"]  # serious, stays serious, then they lighten it themselves
    sits, ev = _sits_and_events(tmp, [("explain how black holes form", 1500), ("why though?", 900), ("and then what?", 700),
                                      ("quick, how big do they get?", 120), ("cool", 0)])
    assert sits[:3] == ["detail"] * 3 and sits[3] == "quick"  # follow-ups stay in the explanation until they ask for quick
    assert ev[:2] == [("detail", "went on"), ("detail", "went on")]  # a two-word question is engagement


def test_disagreement_isnt_a_mistake_but_a_wrong_fact_is(tmp):
    _, ev = _sits_and_events(tmp, [("I think pineapple on pizza is great", 200), ("that's wrong, it's objectively the best topping", 250), ("ok", 0)])
    assert ev[0] == ("debate", "disagreed")
    _, ev = _sits_and_events(tmp, [("what's the capital of australia?", 40), ("that's wrong, it's canberra not sydney", 60), ("ok", 0)])
    assert ev[0] == ("quick", "wrong")
    _, ev = _sits_and_events(tmp, [("quick, 2+2?", 3), ("tl;dr lol", 40), ("haha", 0)])
    assert ev[0] == ("quick", "laughed or warm")  # a joke about a tiny answer, not a complaint


def test_a_change_that_only_buys_laughs_or_agreement_isnt_better(tmp):
    o = O.Outcomes(tmp / "o.json")
    _talk(o, [("tell me about octopuses and their arms", 600)] + [("wait, and how do the arms think on their own then?", 600)] * 6
          + [("ok", 0)])
    o.thought("rethought: x (view noted)")
    o.thought("rethought: y (view noted)")
    o.mark("More jokes")
    o.data["marks"][-1]["at"] = (datetime.now() - timedelta(days=6)).isoformat(timespec="minutes")
    _talk(o, [("lol", 200)] + [("haha nice", 200)] * 9 + [("ok", 0)])
    for _ in range(3):
        o.thought("rethought: z -> whatever they said")
    got = o.verdicts()[0]
    assert "pleasing, not better" in got and "check you're not just agreeing" in got
