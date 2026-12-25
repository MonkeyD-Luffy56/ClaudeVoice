"""The chat history: a full history still shows new messages, and old ones go to the archive, not away."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from claude_voice.chat import ChatLog  # noqa: E402


def _full(path: Path, n: int = 300) -> None:
    path.write_text(json.dumps([{"at": f"2026-11-{1 + i % 28:02d}T10:00:00", "who": "you", "text": f"old {i}", "kind": "reply"}
                                for i in range(n)]), encoding="utf-8")


def test_a_full_history_still_shows_new_messages(tmp):
    _full(tmp / "chat.json")
    c = ChatLog(tmp / "chat.json")
    new, seen, redraw = c.since(0)
    assert len(new) == 300 and seen == 300 and not redraw  # a window opening shows all of it
    c.add("you", "hello")
    new, seen, redraw = c.since(seen)
    assert [m["text"] for m in new] == ["hello"] and not redraw  # was missed when counting by length
    c.add("her", "hi!")
    new, seen, _ = c.since(seen)
    assert [m["text"] for m in new] == ["hi!"]
    assert c.since(seen)[0] == []


def test_old_messages_go_to_the_archive(tmp):
    _full(tmp / "chat.json")
    c = ChatLog(tmp / "chat.json")
    c.add("you", "the newest")
    assert len(c.items) == 200 and c.items[-1]["text"] == "the newest"
    assert len(json.loads((tmp / "chat.json").read_text(encoding="utf-8"))) == 200
    archived = [json.loads(line) for f in sorted((tmp / "chat_archive").glob("*.jsonl"))
                for line in f.read_text(encoding="utf-8").splitlines()]
    assert len(archived) == 101 and {m["text"] for m in archived} | {m["text"] for m in c.items} == \
        {f"old {i}" for i in range(300)} | {"the newest"}  # nothing lost
    assert [f.name for f in (tmp / "chat_archive").iterdir()] == ["2026-11.jsonl"]


def test_a_window_far_behind_redraws(tmp):
    c = ChatLog(tmp / "chat.json")
    c.add("you", "first")
    seen = c.since(0)[1]
    for i in range(400):
        c.add("you", f"m{i}")
    new, now, redraw = c.since(seen)
    assert redraw and new[-1]["text"] == "m399" and now == 401
