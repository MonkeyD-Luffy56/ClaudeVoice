"""The written chat and the permission model: answers in writing, notes while you're busy, a yes only when it matters."""

import json
import threading
import time

from claude_voice.chat import ChatChannel, ChatLog
from claude_voice.routine import State, choose

try:
    from claude_voice import actions as A
except ImportError:  # no pynput in the container
    A = None


def test_history_is_kept_and_picks_up_where_you_left_off(tmp):
    seen = []
    log = ChatLog(tmp / "chat.json", seen.append)
    log.add("you", "the build failed again, love that for me")
    log.add("her", "Love it for you too. Paste the error.")
    log.add("her", "Found out why eels go so far", "note")
    log.add("you", "my password is hunter2")
    assert len(seen) == 4 and log.unread == 1
    again = ChatLog(tmp / "chat.json")
    assert [m["who"] for m in again.items] == ["you", "her", "her", "you"]
    text = again.context()
    assert "build failed" in text and "Paste the error" in text and "hunter2" not in text
    assert ChatLog(tmp / "none.json").context() == ""
    for i in range(400):
        log.add("you", f"line {i}")
    kept = ChatLog(tmp / "chat.json").items
    archived = [json.loads(x) for f in (tmp / "chat_archive").glob("*.jsonl") for x in f.read_text(encoding="utf-8").splitlines()]
    assert 200 <= len(kept) <= 300 and len(kept) + len(archived) == 404  # the oldest moved to the archive, none lost
    assert not any("hunter2" in m["text"] for m in archived) and any("password or code" in m["text"] for m in archived)


def test_replies_are_written_and_questions_need_a_click(tmp):
    log = ChatLog(tmp / "chat.json")
    shown = []
    ch = ChatChannel(log, lambda m, answer: shown.append((m, answer)), seconds=5)
    ch.say("Done. Made the folder and the file.")
    assert log.items[-1] == {**log.items[-1], "who": "her", "kind": "reply"}

    got = []
    t = threading.Thread(target=lambda: got.append(ch.confirm("Delete the old logs folder?")))
    t.start()
    for _ in range(100):
        if shown:
            break
        time.sleep(0.01)
    assert shown and shown[0][0] == "Delete the old logs folder?" and log.items[-1]["kind"] == "question"
    shown[0][1](True)
    t.join(2)
    assert got == [True] and log.items[-1]["text"] == "Yes"
    quick = ChatChannel(log, None, seconds=0.05)
    assert quick.confirm("Uninstall it?") is False and log.items[-1]["text"] == "(no answer)"


def test_while_you_type_away_it_leaves_a_note_instead_of_talking(tmp):
    busy = dict(deep=True, share=True, since_share=9e9, since_talk=9e9, hour=15)
    assert choose(State(**busy)) == "note"
    assert choose(State(**{**busy, "serious": True})) != "note"
    assert choose(State(**{**busy, "since_talk": 100})) != "note"
    assert choose(State(**{**busy, "deep": False})) == "share"


def test_routine_steps_run_without_asking_and_dangerous_ones_still_ask(tmp):
    if A is None:
        return
    for cmd in ("New-Item -ItemType Directory notes", "Copy-Item a.txt b.txt", "Move-Item a.txt done\\a.txt", "Rename-Item a.txt b.txt",
                "Add-Content log.txt 'hi'", "Get-ChildItem", "mkdir notes"):
        assert not A.RISKY.search(cmd), cmd
    for cmd in ("Remove-Item -Recurse old", "del a.txt", "Set-Content a.txt x", "echo x > a.txt", "Stop-Process -Name chrome",
                "winget install x", "Invoke-WebRequest http://x -OutFile y", "Set-ExecutionPolicy Bypass", "shutdown /s"):
        assert A.RISKY.search(cmd), cmd
    from claude_voice import config
    old = config.BACKUPS
    config.BACKUPS = tmp / "backups"
    try:
        asked = []
        act = A.Actions.__new__(A.Actions)
        act.confirm = lambda q: asked.append(q) or False
        act._path = lambda p: tmp / p
        (tmp / "notes.txt").write_text("old words", encoding="utf-8")
        out = act._write_file("notes.txt", "new words", False)
        assert not asked and (tmp / "notes.txt").read_text(encoding="utf-8") == "new words"
        kept = list((tmp / "backups" / "files").rglob("notes.txt"))
        assert len(kept) == 1 and kept[0].read_text(encoding="utf-8") == "old words" and "old one is in" in out
    finally:
        config.BACKUPS = old


def test_her_reply_shows_while_she_writes_it(tmp):
    from unittest.mock import MagicMock
    try:
        from claude_voice import main as Mn
    except ImportError:  # no pynput where her own changes are tested
        return

    seen = []
    a = Mn.Assistant.__new__(Mn.Assistant)
    a.chat = ChatLog(tmp / "chat.json", seen.append)
    a._channel, a._say = object(), lambda *k: None
    raw = '{"say": "Eels follow magnetic maps, roughly.", "mood": "curious"}'

    def ask(message, image=None, on_partial=None, why=""):
        for i in range(1, len(raw) + 1):
            on_partial(raw[:i])
        return raw

    a.brain = MagicMock(ask=ask)
    reply, speech = a._ask("why do eels migrate?")
    speech.join()
    shown = [m for m in seen if m["kind"] == "live"]
    assert reply["say"] == "Eels follow magnetic maps, roughly." and 1 <= len(shown) <= 4  # a few updates, not one per character
    assert a.chat.live == "" and not a.chat.items  # never saved; the finished line is what's kept
    a.chat.writing("half a sent")
    a.chat.add("her", "half a sentence, finished")
    assert a.chat.live == ""
