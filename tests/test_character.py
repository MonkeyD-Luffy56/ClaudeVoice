"""Who it is: identity, feelings, and where conversations may and may not end up."""

from claude_voice.heart import Heart
from claude_voice.identity import Identity


def test_identity_keeps_reasons_and_refuses_secrets(tmp):
    me = Identity(tmp / "identity.json")
    assert me.apply([{"section": "interests", "text": "Sundials and how they drift", "why": "read about one"}]) == 1
    assert me.apply([{"section": "interests", "text": "the password is hunter"}]) == 0
    assert me.apply([{"section": "interests", "text": "", "replaces": "Sundials"}]) == 0  # no reason given
    assert me.apply([{"section": "interests", "text": "", "replaces": "Sundials", "why": "done with it"}]) == 1
    assert "Sundials" in str(me.data["development"]["changed_opinions"])
    assert Identity(tmp / "identity.json").data == me.data


def test_feelings_fade_mix_and_come_back(tmp):
    h = Heart(tmp / "heart.json")
    assert h.feel("curiosity", 0.5, "a strange fossil drawer in the museum") and h.feel("frustration", 0.4, "x")
    assert {"curiosity", "frustration"} <= {n for n, _, _ in h.now()}
    assert not h.feel("world domination", 0.5) and not h.feel("pride", 0)
    h.data["history"] = [{"at": "2026-01-02T10:00:00", "feeling": "nostalgia", "why": "the fossil drawer in the museum"}]
    assert "2026-01-02" in h.recall("do you remember that museum with the fossil drawer?")
    assert h.recall("the museum and the fossil drawer again") == ""  # not over and over
    assert h.recall("what's the weather") == ""
    h.save(now=True)
    assert "nostalgia" in Heart(tmp / "heart.json").data["feelings"]


def test_damaged_files_are_set_aside(tmp):
    (tmp / "heart.json").write_text("{bad", encoding="utf-8")
    assert Heart(tmp / "heart.json").now() is not None and (tmp / "heart.bad.json").exists()
