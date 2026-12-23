"""The corner of the desktop, with pieces it designed itself."""

from claude_voice.room import PIECES, Room

MUSHROOM = {"name": "Mushroom!", "pixels": ["..RR..", ".RRRR.", "RRWRRR", "..WW..", "..WW.."], "use": "rest"}


def test_own_designs(tmp):
    r = Room(tmp / "room.json")
    assert r.make(MUSHROOM) == "mushroom" and "mushroom" in r.pieces
    assert r.draw(3).any() and r.piece("mushroom")[2] == 4
    r = Room(tmp / "room.json")
    assert "mushroom" in r.pieces and "mushroom" in r.prompt()
    for change in ({"name": "desk"}, {"name": ""}, {"pixels": ["ZZZ"] * 3}, {"pixels": ["RR", "R"]}, {"pixels": ["R" * 99] * 3}, {"pixels": "x"}):
        assert r.make({**MUSHROOM, **change}) == ""
    assert r.make("x") == "" and r.make(None) == ""


def test_arranging(tmp):
    r = Room(tmp / "room.json")
    r.make(MUSHROOM)
    assert r.arrange({"pieces": ["globe", "laser", "mushroom", "window", "lamp", "plant", "shelf"], "side": "left"})
    assert len(r.pieces) <= 6 and {"chair", "desk", "mushroom"} <= set(r.pieces) and "laser" not in r.pieces
    assert r.arrange({"pieces": ["desk", "globe", "chair"]}) and r.pieces == ["desk", "globe", "chair"]
    assert not r.arrange("x")
    for p in PIECES:
        r.pieces = [p]
        assert r.draw(4, books=30, hour=22).any()
