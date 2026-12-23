"""Fewer, smaller Claude calls, decided locally: overheard speech, glances at the screen and their screenshots."""

import types

try:
    from claude_voice import main as M
except ImportError:  # no pynput where her own changes are tested
    M = None


def test_overheard_speech_is_sorted_out_here(tmp):
    if M is None:
        return
    meant = M.meant_for_me
    # what the TV, songs and other people say: never sent
    for text in ("Thank you. Thank you. Thank you.", "And I'll see you next time.", "What are you doing? What are you doing?",
                 "Are you ready?", "What do you mean?", "and the experiment had just ended, but before leaving he turned around"):
        assert not meant(text, 5000, True, False), text
        assert not meant(text, 5000, False, True), text
    # plainly to her: sent
    assert meant("Hey, click Instagram.", 900, False, False)
    assert meant("open spotify", 5000, True, False) and not meant("open spotify", 5000, False, False)  # only if you're at the PC
    assert meant("Have you moved the files?", 20, False, False) and meant("have you moved the files?", 400, False, False)
    assert meant("your thoughts?", 240, True, False) and meant("what's up?", 40, False, False)
    assert meant("which language is it?", 25, False, True)  # carrying on a talk, even with a video on
    assert not meant("which language is it?", 600, False, True)
    assert meant("hey, pause the video", 5000, False, True) and not meant("pause the video", 5000, False, True)
    assert not meant("thank you", 600, True, False) and meant("thanks, can you also close chrome?", 20, True, False)


def test_a_screen_she_already_remarked_on_isnt_sent_again(tmp):
    if M is None:
        return
    a = M._gist("Bigg Boss season eighteen episode forty two highlights eviction voting results tonight")
    b = M._gist("Bigg Boss season eighteen episode forty two highlights eviction voting results tonight live")
    c = M._gist("Python traceback KeyError settings file missing line forty")
    assert M.seen_before(b, [a]) and not M.seen_before(c, [a]) and not M.seen_before(set(), [a])


def test_a_screenshot_only_when_the_text_isnt_enough(tmp):
    if M is None:
        return
    a = M.Assistant.__new__(M.Assistant)
    text = ["word " * 200]
    a.screen = types.SimpleNamespace(screen_text=lambda limit: text[0])
    s = lambda kind, mood="": types.SimpleNamespace(kind=kind, mood=mood)
    assert not a._needs_picture(s("code")) and not a._needs_picture(s("reading"))
    assert a._needs_picture(s("video")) and a._needs_picture(s("game")) and a._needs_picture(s("code", "worried"))
    assert a._needs_picture(s("code"), drafting=True)
    text[0] = "OK"
    assert a._needs_picture(s("reading"))  # little to read: the picture is what's there


def test_glances_have_their_own_small_conversation(tmp):
    if M is None:
        return
    from unittest.mock import MagicMock

    a = M.Assistant.__new__(M.Assistant)
    asked = []
    a.observer = types.SimpleNamespace(name="observer", conversation=1, prepare=lambda: None,
                                       ask=lambda m, **k: asked.append(k.get("why")) or '{"say": "Nice traceback."}')
    a.brain = types.SimpleNamespace(name="live", conversation=1, ask=lambda *x, **k: 1 / 0)
    a._sent, a._viewer, a._said_alone, a.commentary, a.last_talk, a.hearing = {}, None, "", "often", -1e9, None
    a.screen = types.SimpleNamespace(screen_text=lambda limit: "word " * 200)
    a._fresh, a.follow_until, a.events = (lambda t: True), 0, MagicMock()
    out = []
    a._out = lambda text, *k, **q: out.append(text)
    s = types.SimpleNamespace(app="Code", title="main.py", kind="code", mood="", mood_text="", lines=[])
    old, M.now_playing = M.now_playing, lambda: ""
    try:
        assert a._glance(s) and asked == ["screen observations"] and out == ["Nice traceback."]
    finally:
        M.now_playing = old
    assert "Nice traceback." in a._said_alone and a._viewer is None and "observer" in a._sent and "live" not in a._sent
