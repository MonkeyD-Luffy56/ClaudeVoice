"""Small talk and reactions on the PC: in character, varied, and never in the way of something serious."""
from claude_voice import persona
from claude_voice.heart import Heart
from claude_voice.identity import Identity


def test_small_talk_only_when_thats_all_it_is(tmp):
    h = Heart(tmp / "heart.json")
    for said in ("hi", "Hey Juniper!", "thanks", "good night", "haha", "how are you?", "what's up", "नमस्ते", "well done", "are you there?", "I'm back"):
        assert persona.chat(said, h), said
    for said in ("hi can you open chrome", "thanks, now fix the test", "how are you going to solve it", "good idea", "nice, but why does it crash?",
                 "yes", "no", "okay", "what's up with this error", "I'm sorry he died", "later I want to go out", "later", "sorry?"):
        assert persona.chat(said, h) is None, said


def test_no_jokes_when_its_serious(tmp):
    h = Heart(tmp / "heart.json")
    feeling, strength, _ = persona.sense("my grandfather is in the hospital")
    assert feeling == "concern"
    h.feel(feeling, strength, "said")
    assert persona.subdued(h) and persona.chat("hi", h) is None


def test_lines_dont_come_round_again_at_once(tmp):
    said = [persona.pick(persona.BORED) for _ in range(len(persona.BORED))]
    assert len(set(said)) == len(said)


def test_senses(tmp):
    for said, feeling in (("YES I finally fixed it", "excitement"), ("guess what", "curiosity"), ("it keeps crashing", "frustration"),
                          ("hahaha", "amusement")):
        assert persona.sense(said)[0] == feeling, said
    for said in ("open chrome", "I deleted it by accident", "what time is it", "my hospital management system project"):
        assert persona.sense(said) is None, said


def test_the_revised_character_replaces_the_old_once(tmp):
    import json
    p = tmp / "identity.json"
    me = Identity(p)
    me.data["identity"] = {"name": "Juniper", "personality": "Composed.", "style": "Plain.", "values": ["Mine"]}
    me.data["preferences"]["likes"] = [{"text": "Tides", "since": "2026-01-01T10:00", "updated": "2026-01-01T10:00", "certainty": "established"}]
    me._save()
    now = Identity(p).data
    assert now["identity"]["version"] == 2 and "nosy" in now["identity"]["personality"] and now["identity"]["values"] == ["Mine"]
    assert now["earlier"][0]["personality"] == "Composed." and now["preferences"]["likes"][0]["text"] == "Tides"
    Identity(p)
    assert len(json.loads(p.read_text(encoding="utf-8"))["earlier"]) == 1


def test_greeting_mentions_only_what_it_was_given(tmp):
    for _ in range(40):
        assert "{" not in persona.greeting() and "days" not in persona.greeting()
        assert "6 days" in persona.greeting(6) and "“Tides”" in persona.greeting(0, "“Tides”")
