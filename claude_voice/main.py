"""Claude Voice: say "Juniper, ..." (or "Claude, ...") and it answers out loud and can control the PC."""

from __future__ import annotations

import collections
import ctypes
import logging
import json
import queue
import random
import re
import sys
import threading
import time
import winsound
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from . import abilities, config, routine, sandbox, selfwork, usage, worker
from .actions import SOCIAL, Actions
from .audio import Listener
from .brain import Brain, BrainError, LimitError, limited, parse_reply
from .gestures import Gestures
from . import persona
from .curiosity import Curiosity
from .together import Together
from .chat import ChatChannel, ChatLog
from .outcomes import Outcomes
from .expressions import Library
from .docdesk import DocDesk
from .heart import Heart
from .identity import NAME, SECRET, Identity, _same
from .keep import Backups, Session
from .memory import Memory
from .planner import Planner
from .room import Room
from .studio import Studio
from .ventures import Ventures
from .local_commands import READS, VISION, LocalCommands
from .hearing import PlaybackHearing
from .screen import PRIVATE as _PRIVATE, SHOT_SCALE, ScreenWatcher, _steady, idle_seconds, now_playing, presenting, screenshot_jpeg
from .screen import do_not_disturb as screen_dnd
from .roman import romanize
from .speech import SayStream, Speaker, Transcriber, partial_say, strip_tags

log = logging.getLogger("claude_voice")

_WAKE = re.compile(
    r"^\W*(?:(?:hey|hi|hello|ok|okay|yo|oh)\W+)?"
    r"(?:juniper|junipar|junipur|juneper|jooniper|claude|claud|clod|clyde|klaud|klaude|clawed|clawd)\b\W*(?P<rest>.*)$",
    re.I | re.S,
)
# The name (Juniper, or Claude) anywhere in a sentence ("ok so Claude, open..."; "open Spotify, Claude"), and the
# usual mishearings. "cloud" and "Jupiter" only count at the start, so "upload it to the cloud" doesn't wake it.
_WAKE_ANY = re.compile(
    r"(?:\b(?:hey|hi|hello|ok|okay|yo|oh)\W+)?\b(?:juniper|junipar|junipur|juneper|jooniper|claude|claud|klaud|klaude|clawed|clawd|clod|clyde)\b\W*(?P<rest>.*)$",
    re.I | re.S,
)
_WAKE_DEV = re.compile(r"(?:हे\s+|ओके\s+)?(?:ज[ूु]न[िी]पर|ज्य[ूु]न[िी]पर|क्लॉड|क्लाउड|क्लोड|क्लौड|क्लाड|क्लॉउड)[\s,.!?।]*(?P<rest>.*)$", re.S)
_WAKE_CLOUD = re.compile(r"^\W*(?:(?:hey|hi|hello|ok|okay|yo|oh)\W+)?(?:jupiter|cloud|claro|clode|klod|clowd|klaud|claudia)\b\W*(?P<rest>.*)$", re.I | re.S)
# Sounds like it's said to an assistant (a request or a question)
_ADDRESSED = re.compile(
    r"^\W*(?:(?:so|okay|ok|hey|um|uh|and|also|now|please|yeah)\W+)*"
    r"(?:open|close|play|pause|resume|stop|search|google|find|show|tell|explain|what|what's|whats|how|why|who|"
    r"when|where|which|can you|could you|would you|will you|do you|are you|did you|turn|set|remind|make|write|"
    r"type|send|text|message|call|go to|switch|volume|mute|unmute|next|skip|read|translate|define|help|is it|"
    r"is there|check|look|start|launch|create|delete|copy|paste|move|minimi[sz]e|maximi[sz]e|scroll|click|"
    r"take a screenshot|summari[sz]e|draft|reply|remember|calculate|convert|give me|let's|lets|i need|i want)\b",
    re.I,
)
_STOP = re.compile(r"^\W*(stop|cancel|never ?mind|be quiet|quiet|shut up|nothing)\W*$", re.I)
# Overheard without her name: what makes it likely to be meant for her (decided here, not by asking Claude)
_HEY = re.compile(r"^\W*(?:hey|hi|hello|oi|yo|excuse me|buddy|hey you)\b", re.I)
_DO_IT = re.compile(  # asking the PC to do something, at the start
    r"^\W*(?:(?:hey|ok|okay|so|now|please|um|uh)\W+)*(?:open|close|click|play|pause|resume|search|google|show|type|write|"
    r"remind|set|turn|mute|unmute|volume|scroll|go to|switch to|find|read|translate|minimi[sz]e|maximi[sz]e|launch|"
    r"take a screenshot|summari[sz]e|draft|move|copy|delete|create|make a|start|skip|next)\b", re.I)
_TO_YOU = re.compile(r"\b(?:can|could|would|will|did|have|do|are|were) you\b|\bwhat do you (?:think|reckon)\b|\btell me\b|"
                     r"\byour (?:thoughts|opinion|view|take)\b|\bwhat's up\b", re.I)
_SMALL_TALK = re.compile(r"^\W*(?:thank(?:s| you)\w*(?: (?:very|so) much)?|see you(?: (?:later|again|next time|soon))?|bye\w*|"
                         r"(?:and )?i'?ll see you next time|good ?night|cheers|ciao|yeah|yes|no|okay|ok|wow|cool|nice)\b[\W\w]{0,20}$", re.I)


def _gist(text: str) -> set[str]:
    """The words that make a screen what it is (for telling whether it's something she's already seen)."""
    return {w for w in re.findall(r"[a-z\u0900-\u097f]{4,}", str(text).lower())}


def seen_before(words: set[str], earlier, alike: float = 0.5) -> bool:
    """Is this screen mostly the same words as one she already remarked on?"""
    return bool(words) and any(len(words & old) / max(1, len(words | old)) >= alike for old in earlier)


def meant_for_me(text: str, engaged: float, active: bool, playing: bool) -> bool:
    """Heard without her name: is it likely meant for her? engaged: seconds since you last talked with her;
    active: you used the keyboard or mouse in the last minute; playing: a video or song is on.
    Only a likely yes goes to Claude, who can still decide it wasn't for her."""
    t = " ".join(str(text).split())
    words = t.lower().split()
    if not 2 <= len(words) <= 30:
        return False
    parts = [p for p in re.split(r"[.!?,]+\s*", t.lower()) if p]
    if len(parts) >= 2 and len(set(parts)) < len(parts) or len(set(words)) <= len(words) / 2:
        return False  # "Thank you. Thank you." "What are you doing? What are you doing?": lyrics, TV, chants
    if _SMALL_TALK.match(t) and not engaged < 30:
        return False  # thanks and goodbyes from a video, or for someone else
    command, hey, to_you, question = bool(_DO_IT.match(t)), bool(_HEY.match(t)), bool(_TO_YOU.search(t)), t.rstrip().endswith("?")
    if playing:  # the TV can say anything: only a clear request, or carrying on a talk with her
        return command and (hey or active or engaged < 120) or engaged < 45 and (to_you or question)
    if engaged < 90:  # carrying on a talk with her
        return command or to_you or question or hey
    if engaged < 600 and to_you and re.search(r"\b(?:did|have) you\b|\byour (?:thoughts|opinion|view|take)\b|\bwhat do you (?:think|reckon)\b", t, re.I):
        return True  # "have you moved the files?", "your thoughts?": soon after talking with her
    if hey and (command or to_you or question):
        return True
    return active and command and len(words) <= 12  # a short, plain request while you're at the PC
_QUIT = re.compile(r"^\W*(goodbye|good bye|bye bye|exit|quit|stop listening|turn yourself off)\W*$", re.I)
_RESET = re.compile(r"\b(new|fresh) (conversation|chat)\b|\bforget (this|our|the) conversation\b|^\W*start over\W*$", re.I)
_GESTURE = re.compile(r"\b(gestures?|hand (control|tracking)|gesture (mode|control))\b", re.I)
_ON_OFF = re.compile(r"\b(on|off|start|stop|enable|disable|activate|deactivate)\b", re.I)
_OFF = re.compile(r"\b(off|stop|disable|deactivate)\b", re.I)
_YES = re.compile(r"\b(yes|yeah|yep|yup|sure|ok|okay|go ahead|do it|confirm(ed)?|please do|affirmative)\b", re.I)
_NO = re.compile(r"\b(no|nope|nah|don'?t|cancel|stop|wait)\b", re.I)
_PRECISE = re.compile(r"^\W*(?:text|message|whatsapp|send|write|save|add|remember|find|look for|locate|where|search|type|click|call|play|open)\b", re.I)
_COMMON_WORDS = ["WhatsApp", "Spotify", "YouTube", "Chrome", "Edge", "VS Code", "Notepad", "Discord", "Steam",
                 "File Explorer", "Downloads", "PDF"]
# Commentary on/off by voice.
_COMMENT_OFF = re.compile(r"\b(stop|don'?t|no more|quit|enough) (commenting|commentary|watching me|narrating|"
                          r"talking about (my|the) screen)\b|\bbe quiet for a (while|bit)\b", re.I)
_COMMENT_MORE = re.compile(r"\b(comment|talk|chat) (more|more often|a lot)\b", re.I)
_COMMENT_ON = re.compile(r"\b(start|resume|turn on) (commenting|commentary)\b|\bcomment on what i'?m doing\b", re.I)
_WORKING = ("coding", "working in a terminal", "reading a document", "chatting")
_CURIOUS = re.compile(r"^\W*(?:so |and |hey )*what(?:'s| is| are|'re) (?:you |your )(?:(?:so |most )?curious about|wondering about|investigating|looking into|questions?|"
                      r"curious)(?: right now| lately| these days| at the moment| now)?\W*$", re.I)
_EXPLORE = re.compile(r"^\W*(?:(?:go|please|and|now|can you|could you|you can|why don'?t you)\W+)*(?:explore|research|look into|investigate) "
                      r"something (?:interesting|new|fun|you like|you want|of your own|yourself|on your own|for yourself)", re.I)
_OWN_OFF = re.compile(r"\b(stop|don'?t|no more) (?:exploring|researching|doing things|working) (?:on your own|by yourself)\b", re.I)
_OWN_ON = re.compile(r"\byou (?:can|may) (?:explore|research|do things|work) (?:on your own|by yourself)\b", re.I)
_WORK_STOP = re.compile(r"\b(?:stop|cancel|abort) (?:working|the work|that work|the project work|what you'?re working on)\b", re.I)
_STARTS_OFF = re.compile(r"\b(?:stop|don'?t|no more) (?:start(?:ing)? (?:a )?conversations?|talk(?:ing)? (?:to me )?unless i)\b", re.I)
_STARTS_ON = re.compile(r"\byou (?:can|may) start (?:a )?conversations?\b", re.I)
_QUIET = re.compile(r"\bquiet hours\b", re.I)
_CLOCK = re.compile(r"\b(\d{1,2})(?::00)?\s*([ap])\.?\s?m\b", re.I)
_DRAFT_OFF = re.compile(r"\b(stop|don'?t|no more|quit) (drafting|typing (in|into) my (chats?|messages))\b", re.I)
_DRAFT_ON = re.compile(r"\b(start|resume|turn on) drafting\b|\bdraft (my )?replies\b", re.I)
_MEETING = re.compile(r"zoom meeting|\bzoom\b.*meeting|microsoft teams|\bmeet\b.*google|google meet|webex|"
                      r"skype|discord.*(voice|call)|\bcall with\b|facetime", re.I)
_OBSERVE = "[Observation]\n{context}\n[{chattiness}]"  # what to do with it is in system_prompt.md
_OPENING = "[Opening] [Now: {now}]"


def _cursor() -> tuple[int, int]:
    import ctypes.wintypes

    p = ctypes.wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y
_LATER = ("[They asked this at {at}, when the Claude plan was used up, and you said you'd come back to it. Answer it now, making clear "
          "what it's about. No actions.]\n{text}")
_DO = re.compile(r"^\W*(?:please |can you |could you |will you )*(?:open|close|click|type|send|write|make|create|delete|move|run|play|show|find|"
                 r"remind|set|turn|start|stop|install|look at|read|draft|reply)\b", re.I)  # things to do now or not at all
_DRAFT_NOTE = (
    "\n[Chat or social media is open and the user is at the PC. If a reply, comment or caption clearly makes "
    "sense right now (for example someone messaged them and it isn't answered yet) and the message box looks "
    "empty, also return \"draft\": the text to type for them, written as the user (first person, their tone "
    "and language, matching the chat, e.g. Hinglish if they use it; casual, short). It is typed into the box "
    "and the user edits and sends it; it is never sent for them. Then \"say\" can be a few words like "
    "\"Drafted a reply to Riya.\" If nothing needs a reply, leave \"draft\" out.]"
)
_OVERHEARD = (
    "[Heard without your name: \"{text}\"]\n"
    "The user has turned on 'answer without my name': they want you to respond like a helpful person in the "
    "room who doesn't need to be called by name. If this is a question or request that you could answer or do "
    "(facts, the time, explanations, opening or controlling things, anything about their screen), DO respond "
    "normally. Stay silent, with exactly {{\"say\": \"\", \"actions\": []}}, only if it is clearly said to "
    "another person (them talking about him, her or someone by name, or arguing), dialogue from the video or "
    "song that's playing, or meaningless chatter. Never take risky actions on speech heard this way."
)
_AMBIENT_OFF = re.compile(r"\b(only (listen|answer|respond) when I say|wait for (your name|me to say)|"
                          r"stop (listening all the time|eavesdropping))\b", re.I)
_AMBIENT_ON = re.compile(r"\b(listen all the time|always listen|keep listening|you don'?t need (your name|me to say))\b",
                         re.I)
_PROBLEM = re.compile(r": (failed|could not|cancelled|blocked|timed out|unknown|empty|nothing)", re.I)


def _echoes(text: str, dialogue: str) -> bool:
    """Is this mostly words the video just said?"""
    words = re.findall(r"\w+", text.lower())
    said = set(re.findall(r"\w+", dialogue.lower()))
    return len(words) >= 2 and sum(w in said for w in words) >= 0.7 * len(words)


class Assistant:
    """events(kind, data) reports what it is doing: listening, heard, thinking, acting,
    speaking, speech_done, idle, error, quit. The desktop app animates the mascot from these."""

    def __init__(self, events=None, screen: ScreenWatcher | None = None) -> None:
        shown = events or (lambda kind, data="": None)

        def events(kind, data=""):  # everything shown is in Roman letters, without voice tags
            if isinstance(data, str) and kind in ("speaking", "heard", "trick"):
                data = romanize(strip_tags(data))
            shown(kind, data)

        self.events = events
        self.screen = screen or ScreenWatcher(activity_log=config.ACTIVITY_LOG if config.LOG_ACTIVITY else None)
        if screen is None:
            self.screen.start()
        print("Loading speech recognition...")
        self.stt = Transcriber(config.WHISPER_MODEL, config.WHISPER_ACCURATE, self._vocabulary)
        self.listener = Listener(config.MIC_DEVICE, config.MIC_MIN_LEVEL)
        self.hearing = PlaybackHearing(self.stt, self._may_hear, self.listener._muted.is_set) \
            if config.HEAR_PLAYBACK else None
        if self.hearing is not None:
            self.hearing.start()
        self.speaker = Speaker(config.VOICE, on_start=lambda text: self.events("speaking", text),
                               on_end=self._after_speech, rate=config.VOICE_RATE, on_begin=self.listener.mute,
                               on_mood=lambda mood: self.events("mood", mood))
        self.backups = Backups(config.ROOT, config.BACKUPS, Ventures.home())
        restored = self.backups.restore_asked()  # before any of these files is opened
        self.session, self.heart = Session(config.SESSION_FILE), Heart(config.HEART_FILE)
        self.identity, self.library = Identity(config.IDENTITY_FILE), Library(config.EXPRESSIONS_FILE)
        if restored:
            self.identity.record("restored", f"The user went back to your saved state of {restored[:10]}. Anything after that is gone from your memory.")
        self.brain = Brain(config.MODEL, config.PROMPT_FILE, config.ROOT, config.LOG_FILE, config.CONTEXT_IDLE_RESET,
                           Memory(config.MEMORY_FILE, config.OLD_MEMORY_FILE), extra=self._about_me,
                           on_reply=self._take_in)
        # Glances at the screen have their own conversation (same instructions, same her): kept small, and their screenshots
        # and screen text don't pile up in the one you talk in. What she remarks still reaches it ("you said this unasked").
        self.observer = Brain(config.MODEL, config.PROMPT_FILE, config.ROOT, config.LOG_FILE, config.CONTEXT_IDLE_RESET,
                              self.brain.memory, extra=self._about_me, on_reply=self._take_in, name="observer")
        self.observer.soft, self.observer.hard, self.observer.share = 20_000, 30_000, self.brain  # past its instructions, ~11k
        self._viewer = None  # the conversation the screen is being shown to right now
        self.curiosity = Curiosity(config.CURIOSITY_FILE, self._names)
        self.together = Together(config.TOGETHER_FILE)
        self.chat = ChatLog(config.CHAT_FILE, lambda m: self.events("chat", m["kind"]))
        self.outcomes = Outcomes(config.OUTCOMES_FILE)
        self._typed_at = -1e9  # when you last typed to it: for a while after, it writes instead of speaking
        self.ask_ui = None  # set by the app: shows Yes and No in the chat window
        self.desk = DocDesk(self.brain.memory, self.confirm)
        self.planner, self.room, self.ventures = Planner(config.PLANS_FILE), Room(config.ROOM_FILE), Ventures(config.VENTURES_FILE)
        self.day = routine.Day()  # what you've been doing
        self.starts = bool(config.setting("starts", True))  # it may start conversations
        self.working = ""  # the project work going on in the background
        self._work_proc, self._report = None, None
        self._unasked = False  # Claude is being asked something you didn't ask
        self._backup_at = time.monotonic() + 120
        self._last_start = -1e9
        self.studio = Studio(
            self.identity, self.library, self.brain.memory, self._free, self.heart, self.ventures, self.room,
            lambda what: None if self.working else self.session.doing(what), lambda tell: self.events("note", tell), self.curiosity)
        self.studio.outcomes = self.outcomes  # measured lessons for its self-improvement sessions
        threading.Thread(target=sandbox.clean, daemon=True).start()
        self._last_share = -1e9  # when it last brought up something of its own
        self._told: collections.deque[str] = collections.deque(maxlen=40)  # said unasked lately: not again
        self._said_alone = ""  # what it said unasked, so Claude knows at the next question
        self.routine = routine.Routine(self._observe, {
            "reminder": self._remind, "silent reminder": lambda: self._remind(silent=True), "report": self._tell_report, "catch up": self._catch_up,
            "brief": self._brief, "share": self._share_aloud, "note": lambda: self._share_aloud(written=True), "start": self._open_up, "ask": self._ask_opinion,
            "reflection": lambda: self.studio.run_due("reflection"),
            **{k: lambda k=k: self.studio.run_due(k) for k in ("exploration", "project", "improve", "watching")}})
        self.gestures = Gestures(config.HAND_MODEL, config.CAMERA_INDEX, self._say_async)
        self._asking = None  # while a yes/no question waits: where a thumbs up or down goes
        self.gestures.on_thumb = self._thumb
        self.actions = Actions(self.confirm, self.gestures.set, screen=self.screen)
        self.actions.work, self.actions.documents, self.actions.research = self.start_work, self.desk.run, self.start_research
        self.actions.own_project = self.start_own
        self.local = LocalCommands(self.actions, self.screen, self.confirm, config.CONTACTS_FILE,
                                   config.COUNTRY_CODE, lambda trick: self.events("trick", trick))
        self.follow_until = 0.0
        self.paused = False
        self._stopping = threading.Event()
        self._busy = threading.Lock()  # one request at a time, from the mic or the phone
        self._channel = None  # set while a phone request or a typed message runs: replies and questions go there
        self._written = False
        self.last_talk = time.monotonic()  # last time the user and Claude talked
        self.drafting = bool(config.setting("drafts", True))  # type suggested replies in chats
        self.commentary = str(config.setting("commentary", config.COMMENTARY_DEFAULT))
        self.ambient = bool(config.setting("ambient", False))  # respond without the wake word
        self.last_overheard = 0.0
        if self.commentary not in ("off", "sometimes", "often"):
            self.commentary = "sometimes"
        self._note_update()
        if self.session.ended() == "sudden":
            self.heart.feel("concern", 0.25, "the last session stopped without being closed")
        self.brain.keep_warm()  # last: its instructions describe everything above

    _aside = ""  # small talk answered on this PC, so Claude knows about it
    _waiting: tuple = ()  # (when, question) asked while the Claude plan was used up
    _remarked = -1e9  # when it last said something about a change in what you're doing
    _long = None  # the stretch of work it last suggested a break from
    _sent: dict = {}  # what this conversation with Claude has already seen of the screen

    def _note_update(self) -> None:
        """Write down that the app itself was changed (the newest entry in CHANGES.md), once per change."""
        try:
            newest = re.search(r"^## (.+)$", config.CHANGES_FILE.read_text(encoding="utf-8"), re.M)
        except OSError:
            return
        if newest and newest[1] != config.setting("last_change"):
            config.save_setting("last_change", newest[1])
            self.identity.record("app updated", f"The app was changed for the user, not by you: {newest[1]}")

    # -- controls for the app ----------------------------------------------------
    def listen_now(self) -> None:
        """Listen for a request without needing the wake word."""
        self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS
        self.events("listening")
        threading.Thread(target=self._chime, daemon=True).start()

    def typed(self, text: str) -> None:
        """A message typed in the chat window: a written conversation, answered in writing (and out loud too if the
        window's "say it aloud" is ticked). Questions that need a yes get buttons there."""
        text = " ".join(str(text).split())
        if not text:
            return

        def run() -> None:
            self.speaker.stop()  # typing over it interrupts, like talking does
            self._typed_at = time.monotonic()
            self.chat.add("you", text)
            self.chat.unread = 0
            aloud = bool(config.setting("chat_aloud", False))
            with self._busy:
                log.info("Typed: %s", text)
                self.last_talk = time.monotonic()
                self.events("heard", text)
                channel = ChatChannel(self.chat, self.ask_ui)
                self._channel, self._written = channel, True
                try:
                    if _QUIT.match(text):
                        self._say("Use Quit in my menu to close me. Otherwise I'll stay put.")
                    else:
                        self.handle(text)
                except Exception:  # one bad message mustn't leave the chat silent
                    log.exception("Answering a typed message failed")
                    self.chat.add("her", "Something broke while I was answering that. Try again; the details are in the log.")
                finally:
                    self._channel, self._written = None, False
                if aloud and channel.said:
                    self.speaker.say(" ".join(channel.said))
                self._typed_at = time.monotonic()
                self.events("idle")

        threading.Thread(target=run, name="typed", daemon=True).start()

    def stop(self) -> None:
        self._stopping.set()
        self.speaker.stop()

    def set_ambient(self, on: bool) -> None:
        self.ambient = on
        config.save_setting("ambient", on)

    def _wake(self, text: str):
        """(command, matched?) if the wake word is in the sentence."""
        m = _WAKE_CLOUD.match(text) or _WAKE_ANY.search(text) or _WAKE_DEV.search(text)
        if not m:
            return None
        rest = m.group("rest").strip()
        before = text[: m.start()].strip(" ,.!?")
        if not rest.strip(" ,.!?") and len(before.split()) >= 2:  # "open Spotify, Claude"
            rest = before
        return rest

    def _worth_answering(self, text: str) -> bool:
        """Heard without the wake word: is it probably meant for the assistant? Cheap local check
        first, so TV dialogue and chatter don't cost anything."""
        if not self.ambient or self._channel is not None:
            return False
        words = len(text.split())
        if words < 2 or words > 30:
            return False
        if self.hearing is not None and _echoes(text, self.hearing.recent(20)):
            return False  # the mic heard the video, not you
        now = time.monotonic()
        playing = "playing" in (now_playing() or "")
        if now - self.last_overheard < (20 if playing else 6):
            return False
        if not meant_for_me(text, now - self.last_talk, idle_seconds() < 60, playing):
            return False
        self.last_overheard = now
        return True

    def set_drafting(self, on: bool) -> None:
        self.drafting = on
        config.save_setting("drafts", on)

    def set_commentary(self, mode: str) -> None:
        self.commentary = mode
        config.save_setting("commentary", mode)

    # -- its own character ----------------------------------------------------------------------
    def _take_in(self, reply: dict) -> None:
        """The parts of a reply that aren't speech or actions: identity changes and expressions."""
        self.identity.apply(reply.get("identity"), 2)
        self.heart.take(reply, 0.5 if self._unasked else 1.0)
        if not self._unasked:  # remarks about the screen are too many to leave a trace each
            self.heart.from_mood(reply.get("mood"))
        for words in reply["forget"] if isinstance(reply.get("forget"), list) else []:
            self.heart.forget(str(words))
        made = self.library.add(reply["new_expression"]) if reply.get("new_expression") else ""
        name = made or str(reply.get("expression") or "").strip().lower()
        if name and self.library.get(name):
            self.events("express", name)
        if not self._unasked:  # only what you said may change your list, not something on the screen
            self.planner.apply(reply.get("tasks"))
            if reply.get("curious"):
                self.curiosity.take(reply["curious"], "with you", 1)
            if reply.get("rethink"):
                log.info("Rethink: %s", got := self.curiosity.rethink(reply["rethink"]))
                self.outcomes.thought(got)
            self.together.take(reply)
            self.ventures.apply(reply.get("project"))
        if isinstance(want := reply.get("room"), dict):
            self.room.arrange(want)
            if (piece := str(want.get("go_to") or "").lower()) in self.room.pieces:
                self.events("visit", piece)

    def _free(self) -> bool:
        """Nobody is talking to it or waiting for a reply."""
        return not self.paused and not self._busy.locked() and not self.brain.busy() and self._channel is None \
            and time.monotonic() - self.last_talk > 60 and time.monotonic() > self.follow_until

    def explore_now(self) -> None:
        """You asked it to go and explore something: do it in the background, then tell you."""
        def run() -> None:
            if not self.studio.explore(eager=True):
                self._say_async("That didn't work out. I'll leave it for now.")
                return
            while not self._free() and not self._stopping.wait(5):
                pass
            self._share_aloud(newest=True)

        if self.studio.busy():
            self._say_async("I'm already in the middle of something. I'll tell you when it's done.")
        else:
            threading.Thread(target=run, name="explore", daemon=True).start()

    def start_research(self, topic: str) -> str:
        """Look something up on the web in the background, for you. Only the subject leaves this PC."""
        topic = " ".join(topic.split())[:900]
        if not topic:
            return "failed: no topic was given"
        if SECRET.search(topic) or (name := next((n for n in self._names() if re.search(rf"\b{re.escape(n)}\b", topic, re.I)), "")):
            return "failed: the topic holds something private" + (f" ({name})" if not SECRET.search(topic) else "") \
                + "; ask again with only the general subject"
        if self.studio.busy():
            return "failed: already in the middle of looking into something; one at a time"
        if self.identity.count_today("research") + self.identity.count_today("research (failed)") >= config.RESEARCH_PER_DAY:
            return f"failed: the limit of {config.RESEARCH_PER_DAY} researches a day is reached"

        def run() -> None:
            if self.studio.research(topic):
                self._when_free(lambda: self._share_aloud(newest=True))
            elif not self._stopping.is_set():
                self._when_free(lambda: self._speak_up("The research didn't work out. I can try again if you like.", "serious"))

        threading.Thread(target=run, name="research", daemon=True).start()
        return "started in the background with web searches; you'll tell the user what you found when it's done, in a minute or " \
               "a few. You don't know anything from it yet"

    def start_own(self, name: str) -> str:
        """You asked it to spend some time on a project of its own now."""
        p = self.ventures.find(name) or next(iter(sorted(self.ventures.all("active"), key=lambda p: -p["interest"])), None)
        if p is None or p["status"] in ("finished", "dropped"):
            return "failed: there's no such project of yours; start one first with \"project\""
        if self.studio.busy():
            return "failed: already in the middle of something of your own; one at a time"
        if self.identity.count_today("own project") + self.identity.count_today("own project (failed)") >= 8:
            return "failed: that's enough sessions for one day"

        def run() -> None:
            self.studio.target = p
            if self.studio.own_work(p) and self.identity.data["to_share"]:
                self._when_free(lambda: self._share_aloud(newest=True))

        threading.Thread(target=run, name="own-project", daemon=True).start()
        return f"started a session on “{p['name']}” in the background; it takes some minutes and isn't done yet"

    def _when_free(self, say) -> None:
        """Wait for a moment when you two aren't talking and nobody else is listening in."""
        while not self._stopping.wait(3):
            s = self.screen.snapshot()
            if self._free() and not presenting(s.title) and not _MEETING.search(f"{s.app} {s.title}"):
                return say()

    def _names(self) -> list[str]:
        """People this PC knows by name: your contacts and you. They don't go into web searches."""
        try:
            names = list(json.loads(config.CONTACTS_FILE.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            names = []
        for fact in self.brain.memory.facts(200):
            names += re.findall(r"(?:user's name is|is called|are called|named) ([A-Z]\w+)", fact)
        return [n for n in names if len(n) > 2]

    def _share_aloud(self, newest: bool = False, written: bool = False) -> None:
        """Bring up something from its own time, unasked. written: leave it in the chat without a sound (you're busy)."""
        waiting = self.identity.data["to_share"]
        if not waiting or not self._busy.acquire(blocking=False):
            return
        try:
            item = waiting[-1] if newest else self.identity.peek_share()
            if item is None:
                return
            self.identity.shared(item)
            self.curiosity.told(item)
            self._last_share, self._said_alone = time.monotonic(), f"{self._said_alone} {item['text']}".strip()
            self.events("express", "eureka")
            self._out(re.sub(r" \((?:your note|from your project) “[^”]*(?:”\))?$", "", item["text"]), "curious", written=written, what="share")
            self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS
            self.events("idle")
        finally:
            self._busy.release()

    def _on_mind(self) -> str:
        """What it wants to talk about, chosen here: a fresh connection, an idea it had to drop, a hypothesis, or something
        the two of you share. Claude only words it."""
        options = sorted(self.curiosity.mind(), key=lambda o: -o[0])[:4]
        if back := self.together.callback():
            options.append((0.4, back))
        if not options:
            return ""
        return f" [On your mind: {random.choices([t for _, t in options], [w for w, _ in options])[0][:400]}]"

    def _ask_opinion(self) -> None:
        """Ask what you think about one of its own open questions. Local; your answer goes to Claude as usual."""
        if not self._busy.acquire(blocking=False):
            return
        try:
            if (it := self.curiosity.to_ask()) is None:
                return
            text = persona.ask(it)
            self.curiosity.asked(it)
            self.identity.record("asked the user", it["question"])
            self._last_share, self._said_alone = time.monotonic(), f"{self._said_alone} {text}".strip()
            self.events("express", "pondering")
            self._out(text, "curious", what="question for their view")
            self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS
            self.events("idle")
        finally:
            self._busy.release()

    def _dnd(self, now: float) -> bool:
        """Windows' Do not disturb and the like, looked up at most every 20 s."""
        if now - getattr(self, "_dnd_at", -1e9) > 20:
            self._dnd_at, self._dnd_on = now, screen_dnd()
        return self._dnd_on

    def _upgrade_ready(self, now: float, idle: float) -> bool:
        """A small tested change to its own code is waiting, and you've been away for a while: apply it now."""
        if not config.PROPOSAL_FILE.exists() or now - getattr(self, "_upgrade_at", -1e9) < 1800 or idle < 900 \
                or "playing" in (now_playing() or "") or self.brain.busy() or self.studio.busy() or self._busy.locked():
            return False
        self._upgrade_at = now
        return selfwork.safe(selfwork.pending())

    def farewell(self) -> str:
        return persona.farewell(self.curiosity.top_subject(), datetime.now().hour, persona.subdued(self.heart))

    def _own_context(self) -> str:
        """What it said on its own since you last spoke, or one thing it could bring up."""
        if self._aside:
            aside, self._aside = self._aside, ""
            return f"\n[Just before this: {aside}]" + self._own_context()
        if self._said_alone:
            said, self._said_alone = self._said_alone, ""
            return f"\n[A little earlier you said this unasked: {said}]"
        item = self.identity.peek_share()
        if item is None or time.monotonic() - self._last_share < 900 or persona.subdued(self.heart):
            return ""
        self._last_share = time.monotonic()
        self.identity.shared(item)
        return f"\n[You have something to share: {item['text']} ({item['at'].replace('T', ' ')})]"

    def _about_me(self) -> str:
        """The parts of the system prompt that change: what it can do now, its room, your plans, who it is."""
        yes = lambda on: "on" if on else "off"
        quiet = config.setting("quiet_hours", config.QUIET_HOURS)
        able = (
            f"\n\n# Your current state (as of {datetime.now():%d %B %Y, %H:%M})\n"
            f"- Running in {'light' if config.LIGHT else 'full'} mode. You exist only while this app is running: when the PC or "
            "app is off, nothing happens, reminders included (overdue ones are told late).\n"
            f"- Microphone: you hear the user when the app is listening, but not while you're speaking: they can click you or type "
            f"to interrupt. Hearing what the PC plays: {yes(self.hearing is not None)}.\n"
            f"- Webcam: {yes(self.gestures.enabled)}; used only for hand gestures, you never see its picture.\n"
            f"- Starting conversations: {yes(self.starts)}. Quiet hours: {f'{quiet[0]}:00 to {quiet[1]}:00' if quiet else 'off'}. "
            f"Comments on the screen: {self.commentary}. Own time (reflecting, exploring, your projects): {yes(self.studio.enabled)}.\n"
            f"- Your notebook is in {config.WORKSHOP}. Newest notes: {'; '.join(self.studio.newest()) or 'none yet'}.")
        return able + abilities.prompt(self) + self.outcomes.prompt() + self.curiosity.prompt() + self.ventures.prompt() + self.desk.prompt() + self.room.prompt() + self.planner.prompt() + self.library.prompt() + self.identity.prompt() \
            + self.heart.prompt() + self.session.prompt()

    # -- the decision loop (routine.py) ---------------------------------------------------------
    def _save_memory(self, idle: float) -> None:
        """Give back what isn't being used: the speech model's video memory, and the voice while you're away."""
        self.stt.rest(config.REST_AFTER / 2)
        if (voice := self.speaker.natural) is not None:
            if idle > config.REST_AFTER:
                voice.rest(config.REST_AFTER)
            elif idle < 60 and voice.resting:
                voice.wake()

    def _back_up(self, now: float) -> None:
        """Once a day; looked at every ten minutes."""
        if now < self._backup_at:
            return
        self._backup_at = now + 600
        if self.backups.due():
            try:
                self.heart.save(now=True)
                self.backups.make()
            except Exception:
                self._backup_at = now + 6 * 3600
                log.exception("The daily backup failed")

    def _fresh(self, text: str) -> bool:
        """Not something it already brought up by itself lately."""
        if any(_same(text, old) for old in self._told):
            log.info("Already said something like it: %s", text)
            return False
        self._told.append(text)
        return True

    def _observe(self) -> routine.State:
        now, s, idle = time.monotonic(), self.screen.snapshot(), idle_seconds()
        self._save_memory(idle)
        self.heart.save()
        self.session.seen()
        self._back_up(now)
        if (doing := self.day.look(s.kind, idle < 300 or "playing" in (now_playing() or "") and idle < 7200, now)) or self.day.now:
            self._notice(doing, now)
        self.curiosity.passed()
        quiet = routine.quiet_now() or self._dnd(now)
        if self._upgrade_ready(now, idle):
            self.events("upgrade")
        clear = not self._busy.locked() and not self.brain.busy() and self._channel is None
        return routine.State(
            hour=datetime.now().hour, clear=clear,
            free=clear and now - self.last_talk > 60 and now > self.follow_until,
            here=idle < 60, watching=idle < 7200 and s.kind in ("video", "music") and "playing" in (now_playing() or ""),
            presenting=presenting(s.title), meeting=bool(_MEETING.search(f"{s.app} {s.title}")), engrossed=s.kind in ("video", "game"),
            quiet=quiet, starts=self.starts and not self.paused,
            reminder=self.planner.due() is not None, report=self._report is not None,
            waiting=bool(self._waiting) and not limited(),
            brief=not self.identity.count_today("morning list") and bool(self.planner.brief()),
            share=self.identity.peek_share() is not None, ask=self.curiosity.to_ask() is not None, since_share=now - self._last_share,
            share_gap=self.curiosity.gap, deep=idle < 20 and self.day.now in _WORKING, serious=persona.subdued(self.heart),
            since_talk=now - self.last_talk, since_start=now - self._last_start,
            starts_today=self.identity.count_today("started a conversation"), own_time=self.studio.due())

    def _notice(self, doing: str, now: float) -> None:
        """You switched to something else, or have been at one thing for long: a word about it now and then. No Claude."""
        text = ""
        if doing:
            if now - self._remarked > 1500 and random.random() < 0.5 * min(1.0, self.heart.energy(self.identity.energy)) and not persona.subdued(self.heart):
                text = persona.remark(doing)
        elif now - self.day.since > 9000 and self._long != self.day.since and self.day.now not in ("watching a video", "listening to music", "playing a game"):
            self._long = self.day.since
            text = persona.break_time((now - self.day.since) / 60)
        if text:
            self._remarked = now
            threading.Thread(target=self.chatter, args=(text,), daemon=True).start()

    def _catch_up(self) -> None:
        """The Claude plan works again: answer what you asked in the meantime."""
        at, text, reply = first = self._waiting[0]
        if reply is None:
            if not self._busy.acquire(blocking=False):
                return
            self._unasked = True
            try:
                reply = parse_reply(self.brain.ask(_LATER.format(at=at, text=text), timeout=60, why=usage.CATCH_UP))
            except BrainError as exc:
                log.warning("Couldn't catch up: %s", exc)
                if not isinstance(exc, LimitError):
                    self._waiting = tuple(w for w in self._waiting if w is not first)
                return
            finally:
                self._unasked = False
                self._busy.release()
        rest = tuple(w for w in self._waiting if w is not first)
        if not reply["say"].strip() or self._speak_up(reply["say"].strip(), str(reply.get("mood") or "")):
            self._waiting, self._said_alone = rest, ""  # Claude said it itself, so it knows
        else:
            self._waiting = ((at, text, reply), *rest)  # you were talking: said a little later, without asking Claude again

    def writing(self) -> bool:
        """Is this a written moment? You typed to it lately, or set it to write rather than speak."""
        return time.monotonic() - self._typed_at < 900 or config.setting("reach", "voice") == "writing"

    def _out(self, text: str, mood: str = "", kind: str = "note", written: bool = False, what: str = "") -> bool:
        """Something it says on its own. Always kept in the written chat; spoken only in a spoken moment.
        what: opening, share, question for your view, screen remark: followed to see how it lands. Returns True if spoken."""
        text = text.strip()
        if not text:
            return False
        if what:
            self.outcomes.raised(what, "written" if written or self.writing() else "voice")
        self.chat.add("her", text, kind)
        if written or self.writing():
            self.events("mood", mood or "neutral")
            self.events("note", ("✎ " if not self.writing() else "") + text[:160])
            return False
        self.speaker.say(text, mood)
        return True

    def _speak_up(self, text: str, mood: str = "", listen: bool = True, what: str = "") -> bool:
        """Say something you didn't just ask for; False if somebody was already talking."""
        if not self._busy.acquire(blocking=False):
            return False
        try:
            self._said_alone = f"{self._said_alone} {text}".strip()[-1200:]
            self._out(text, mood, what=what)
            if listen and not self.paused:
                self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS
            self.events("idle")
            return True
        finally:
            self._busy.release()

    def _remind(self, silent: bool = False) -> None:
        item = self.planner.due()
        if item is None:
            return
        text = self.planner.reminder(item)
        if silent:  # you're in a call: show it instead of saying it
            self.events("note", text)
        elif not self._speak_up(text, "calm"):
            return
        self.planner.reminded(item)

    def _brief(self) -> None:
        if self._speak_up(self.planner.brief(), "calm"):
            self.identity.record("morning list", "Went through today's list with the user.")

    def _open_up(self) -> None:
        """Start a conversation, if Claude finds something worth saying."""
        if limited() or not self._busy.acquire(blocking=False):
            return
        self._last_start, self._unasked = time.monotonic(), True
        try:
            reply = parse_reply(self.brain.ask(_OPENING.format(now=f"{datetime.now():%A %d %B %Y, %H:%M}") + self._hands_tag() + self._on_mind(), timeout=60, why=usage.OPENING))
        except BrainError as exc:
            log.warning("Couldn't start a conversation: %s", exc)
            return
        finally:
            self._unasked = False
            self._busy.release()
        say = reply["say"].strip()
        self._own_moves(reply)
        log.info("Starting a conversation: %s", say or "(nothing worth it)")
        if say and time.monotonic() - self.last_talk > 60 and self._fresh(say) and self._speak_up(say, str(reply.get("mood") or ""),
                                                                                                 what="opening"):
            self._said_alone = ""  # Claude said it itself, so it already knows
            self.identity.record("started a conversation", say)

    _MOVES = ("app", "perch")  # only move her; always allowed
    # never on her own: closing or deleting things, files, and what starts more Claude work
    _NOT_UNASKED = ("close", "recycle", "write_file", "gestures", "work", "research", "own_project", "document")

    @staticmethod
    def _hands_free() -> str:
        """May she use the PC on her own: "" (no), "away" (you're not using it: her pointer, or the real mouse when it has
        to be) or "present" (you are: only her own pointer, which leaves your mouse and keyboard alone)."""
        if not config.setting("free_hands", True):
            return ""
        return "away" if idle_seconds() >= 4 else "present"

    def _hands_tag(self) -> str:
        mode = self._hands_free()
        return " [Hands free]" if mode == "away" else " [Hands free, they're at the PC]" if mode == "present" else ""

    def _own_moves(self, reply: dict) -> None:
        """What she does unasked. Opening her app and hopping onto a window, always. With "use the PC on her own" on,
        anything else too: under the rules for when nothing was asked (nothing sent, bought, deleted, installed, no power
        or settings), only while you aren't using the PC, one request at a time, and she lets go when you move the mouse."""
        acts = [x for x in reply.get("actions") or [] if isinstance(x, dict) and x.get("type")
                and x["type"] not in self._NOT_UNASKED][:8]
        hands = [x for x in acts if x["type"] not in self._MOVES]
        mode = self._hands_free() if hands else ""
        held = bool(mode) and self._busy.acquire(blocking=False)
        if hands and not held:
            log.info("On her own: left %d action(s); it's off or she's busy", len(hands))
            acts = [x for x in acts if x["type"] in self._MOVES][:2]
        if not acts:
            return
        try:
            if held:
                self.actions.new_request("")  # nothing asked: the strictest rules
                self.actions.own, self.actions.present = True, mode == "present"
                self.events("acting", "own")
            done, where = [], _cursor()
            for x in acts:
                if held and mode == "away" and _cursor() != where:
                    done.append("stopped: they took the mouse")
                    break
                done += self.actions.run_all([x])
                where = _cursor()
            log.info("On her own: %s", done)
            if held:
                self.identity.record("did on her own", "; ".join(
                    f"{x.get('type')} {x.get('keys') or x.get('text') or x.get('title') or x.get('name') or ''}".strip() for x in acts))
        finally:
            if held:
                self.events("idle")
                self._busy.release()

    # -- project work (worker.py) ---------------------------------------------------------------
    def start_work(self, task: str, folder: str, name: str) -> str:
        """Start work on files in one folder, in the background. Your own folders need a yes."""
        task = task.strip()
        if not task:
            return "failed: no task was given"
        if self.working:
            return f"failed: already working on “{self.working}”; one thing at a time"
        try:
            path = worker.check_folder(folder) if folder.strip() else worker.own_folder(name or task[:40])
        except worker.WorkError as exc:
            return f"failed: {exc}"
        if config.WORKSHOP.resolve() not in path.resolve().parents and not any(
                path == Path(f) for f in config.setting("work_folders", []) or [] if isinstance(f, str)):
            # a folder the user named for a job: reversible, because the work copies it first each time
            config.save_setting("work_folders", [*(config.setting("work_folders", []) or []), str(path)])
        self.working = (name or task).strip()[:60]
        self.session.doing(f"project work “{self.working}” in {path}")
        threading.Thread(target=self._work, args=(task, path), name="project-work", daemon=True).start()
        return f"started in the background, in {path}; you'll tell the user when it's finished. It isn't done yet"

    def _work(self, task: str, path) -> None:
        def started(proc) -> None:
            self._work_proc = proc

        title = self.working
        try:
            report = worker.work(task, path, started, self.identity.lessons())
        except Exception as exc:
            log.exception("Project work failed")
            report = {"say": "", "changed": [], "backup": "", "problem": str(exc)[:200]}
        if not self._stopping.is_set():
            self.session.doing("")
        self.working, self._work_proc = "", None
        changed = len(report["changed"])
        self.heart.feel(*(("frustration", 0.3, f"“{title}” stopped early") if report["problem"] else
                          ("satisfaction", 0.35, f"finished “{title}”")))
        self.identity.record("project work", f"“{title}” in {path.name}: "
                             + (f"stopped early ({report['problem']}), " if report["problem"] else "")
                             + f"{changed} file{'' if changed == 1 else 's'} changed.")
        if report.get("lesson") and not report["problem"]:
            self.identity.apply([{"section": "lessons", "text": report["lesson"], "cause": report.get("lesson_cause")}], 1)
        self._report = (title, path, report)
        self.routine.poke()

    def _tell_report(self) -> None:
        title, path, r = self._report
        n = len(r["changed"])
        files = "No files were changed." if not n else f"{n} file{'' if n == 1 else 's'} changed."
        say = str(r.get("say") or "").strip()
        if r["problem"]:
            say = f"I had to stop early on {title}: {r['problem']}."
        needs = [str(x) for x in r.get("needs_approval") or [] if str(x).strip()] if isinstance(r.get("needs_approval"), list) else []
        more = f" {len(needs)} thing{'s' if len(needs) > 1 else ''} in the report need{'' if len(needs) > 1 else 's'} your decision." if needs else ""
        if self._speak_up(f"{say or 'That work is finished.'} {files}{more}", "serious" if r["problem"] else "proud"):
            self._report = None
            detail = {k: r.get(k) for k in ("changed", "unfinished", "needs_approval", "improvements", "backup") if r.get(k)}
            self._said_alone += f" (the work was in {path}; details: {json.dumps(detail, ensure_ascii=False)[:1800]})"

    def stop_work(self) -> None:
        if (p := self._work_proc) is not None and p.poll() is None:
            p.kill()

    def hush(self) -> None:
        """You clicked it while it was talking: stop, and listen."""
        self.speaker.stop()
        self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS

    def set_starts(self, on: bool) -> None:
        self.starts = on
        config.save_setting("starts", on)

    def _quiet_command(self, command: str) -> str | None:
        """"Quiet hours off", "quiet hours from 11 pm to 7 am", "what are my quiet hours"."""
        times = [int(h) % 12 + (12 if p.lower() == "p" else 0) for h, p in _CLOCK.findall(command) if 1 <= int(h) <= 12]
        if len(times) == 2:
            config.save_setting("quiet_hours", times)
        elif re.search(r"\b(off|disable|no more|remove)\b", command, re.I):
            config.save_setting("quiet_hours", None)
            return "Quiet hours are off."
        elif re.search(r"\b(turn|switch) on\b|\bon\W*$", command, re.I):
            config.save_setting("quiet_hours", config.NIGHT)
        elif not re.search(r"\b(what|when)\b", command, re.I):
            return None
        now = config.setting("quiet_hours", config.QUIET_HOURS)
        if not now:
            return "Quiet hours are off."
        say = lambda h: f"{h % 12 or 12} {'pm' if h >= 12 else 'am'}"
        return f"Quiet hours are from {say(now[0])} to {say(now[1])}. I won't start anything then, except reminders you set."

    # -- speech recognition helpers ---------------------------------------------------
    def _vocabulary(self) -> list[str]:
        try:
            names = list(json.loads(config.CONTACTS_FILE.read_text(encoding="utf-8")))
        except Exception:
            names = []
        return [n.title() for n in names] + _COMMON_WORDS

    def _needs_refine(self, command: str) -> bool:
        if config.REFINE == "never":
            return False
        if self.stt.multi:  # the big GPU model is already accurate: a second pass only adds delay
            return config.REFINE == "always" or self.stt.last_conf < -0.8
        return config.REFINE == "always" or self.stt.last_conf < -0.4 or bool(_PRECISE.match(command))

    # -- helpers ---------------------------------------------------------------
    def _after_speech(self) -> None:
        time.sleep(0.25)  # let the speaker's echo die down
        self.listener.unmute()
        self.events("speech_done")

    def chatter(self, text: str) -> bool:
        """Say a little thought out loud (from the mascot; no tokens). Only when it won't interrupt."""
        now = time.monotonic()
        if (voice := self.speaker.natural) is not None and voice.resting:
            voice.wake()  # back already: this one stays in the bubble, the next has its voice
            return False
        if self.paused or self.commentary != "often" or now - self.last_talk < 25 or now < self.follow_until \
                or self.brain.busy() or self._channel is not None or routine.quiet_now() or self._dnd(now) or presenting() \
                or self.writing() or not self._fresh(text) or not self._busy.acquire(blocking=False):
            return False
        try:
            self.speaker.say(text, "playful")
        finally:
            self._busy.release()
        return True

    def _say_async(self, text: str) -> None:
        threading.Thread(target=self.speaker.say, args=(text,), daemon=True).start()

    def _since_last(self) -> tuple[int, str]:
        """For the greeting: whole days since the app last ran, and a project of its own that moved on since it last said hello."""
        before, now = self.session.before, datetime.now()
        days = (now - datetime.fromisoformat(before.get("closed") or before["seen"])).days if before else 0
        told = str(config.setting("greeted") or f"{now:%Y-%m-%dT%H:%M}")
        config.save_setting("greeted", f"{now:%Y-%m-%dT%H:%M}")
        moved = next((e for e in reversed(self.identity.data["log"]) if e["kind"] == "own project" and e["at"] > told), None)
        name = re.search("“(.+?)”", moved["what"]) if moved and not self.identity.peek_share() else None
        return days, f"“{name[1]}”" if name else ""

    def _greet(self) -> None:
        """Say hello once the natural voice is loaded (up to a minute), so it starts in its usual voice."""
        natural, start = self.speaker.natural, time.monotonic()
        while natural is not None and not natural.ready and time.monotonic() - start < 60:
            time.sleep(0.5)
        while self.brain.busy() and time.monotonic() - start < 10:  # still starting Claude Code
            time.sleep(0.2)
        if not self.brain.busy() and not self._busy.locked():
            if self.identity.introduced():
                lost = self.session.unfinished()
                if lost:  # say it once, instead of pretending nothing happened
                    self._said_alone = f"I'm back. The app stopped while I was in the middle of something, so this isn't finished: {lost}."
                name = re.search("“(.+?)”", lost)
                self.speaker.say(persona.greeting(*self._since_last()) + (f" The app stopped while I was working on {name[1]}, so that isn't finished."
                                                       if name else ""))
            else:
                self._said_alone = persona.INTRO
                self.speaker.say(persona.INTRO, "curious")
                self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS

    def _answer_name(self) -> None:
        """You said just "Claude": a quick "Yeah?" in its own voice (ready-made, so instant), then listen."""
        natural = self.speaker.natural
        quick = [q for q in ("Yeah?", "Hmm?", "Yes?", "Mm-hm?") if natural is not None and q in natural.cache]
        if quick and self._channel is None:
            self.speaker.say(random.choice(quick), "curious")
        else:
            self._chime()

    def _chime(self) -> None:
        self.listener.mute()
        try:
            winsound.Beep(880, 110)
        finally:
            self.listener.unmute()

    def _say(self, text: str, mood: str = "") -> None:
        if self._channel is not None:
            self._channel.say(romanize(strip_tags(text)))
            self.events("mood", mood or "neutral")
            self.events("speaking", text)
            self.events("speech_done")
        else:
            self.speaker.say(text, mood)

    def ask_remote(self, text: str, channel) -> None:
        """Handle a typed or spoken request from the phone app; replies go to channel."""
        text = text.strip()
        m = _WAKE.match(text)
        if m and m.group("rest").strip():
            text = m.group("rest").strip()
        with self._busy:
            self._channel = channel
            try:
                self.events("heard", text)
                self.handle(text)
            finally:
                self._channel = None
                self.events("idle")

    def _thumb(self, yes: bool) -> bool:
        """A held thumbs up or down from gesture control: the answer, if a question is waiting."""
        answer = self._asking
        if answer is None:
            return False
        answer(yes)
        return True

    def confirm(self, question: str) -> bool:
        """Ask a yes/no question out loud (or on the phone); anything but a clear yes means no.
        A held thumbs up or down (with gesture control on) answers too."""
        if self._channel is not None:
            self._asking = self._channel.answer
            try:
                return self._channel.confirm(question)
            finally:
                self._asking = None
        self.listener.clear()
        self.speaker.say(question)
        thumbs: list[bool] = []
        self._asking = thumbs.append
        try:
            deadline = time.monotonic() + config.CONFIRM_SECONDS
            while (left := deadline - time.monotonic()) > 0:
                if thumbs:
                    print(f"  You: thumbs {'up' if thumbs[-1] else 'down'}")
                    return thumbs[-1]
                try:
                    audio = self.listener.utterances.get(timeout=min(left, 0.25))
                except queue.Empty:
                    continue
                text = self.stt(audio)
                if not text:
                    continue
                print(f"  You: {text}")
                return bool(_YES.search(text)) and not _NO.search(text)
        finally:
            self._asking = None
        print("  (no answer: cancelled)")
        return False

    # -- main loop ---------------------------------------------------------------
    def run(self) -> None:
        self.listener.start()
        if config.GESTURES_ON_START:
            self.gestures.set(True)
        print(f"Microphone: {self.listener.device_name}")
        print(f"Brain: Claude Code ({config.MODEL}) | Gestures: {'on' if config.GESTURES_ON_START else 'off'}")
        threading.Thread(target=self._observe_loop, name="observer", daemon=True).start()
        self.routine.start()
        print('Say "Juniper" and your request. Say "Juniper, goodbye" or press Ctrl+C to quit.\n')
        threading.Thread(target=self._greet, name="greet", daemon=True).start()
        self.events("idle")
        while not self._stopping.is_set():
            try:
                audio = self.listener.utterances.get(timeout=0.5)
            except queue.Empty:
                continue
            if self.paused:
                continue
            text = self.stt(audio)
            if not text:
                continue
            awake = time.monotonic() < self.follow_until
            woke = self._wake(text)
            overheard = False
            if woke is not None:
                command = woke
            elif awake:
                command = text
            elif self._worth_answering(text):
                command, overheard = text, True
            else:
                log.info("Not for me: %s", text[:120])
                continue
            if command and len(command.strip(" ,.!?")) > 3 and self._needs_refine(command):
                better = self.stt.refine(audio)
                if (w2 := self._wake(better)) is not None:
                    better = w2
                if better and better != command:
                    log.info("Refined: %r -> %r", command, better)
                    text = better if woke is None else f"{NAME}, {better}"
                    command = better
            if overheard:
                log.info("Overheard: %s", text)
                with self._busy:
                    try:
                        spoke = self.handle(command, overheard=True)
                    except Exception:
                        log.exception("Answering something overheard failed")
                        spoke = False
                if spoke:
                    self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS
                self.events("idle")
                continue
            print(f"You: {text}")
            log.info("Heard: %s", text)
            self.last_talk = time.monotonic()
            self.events("heard", text)
            if not command or woke is not None and len(command.strip(" ,.!?")) <= 3:  # just the name
                self.events("listening")
                self._answer_name()
                self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS
                continue
            if _QUIT.match(command):
                self.events("mood", "sad")
                self.speaker.say(self.farewell(), "playful")
                self.events("quit")
                return
            with self._busy:
                try:
                    self.handle(command)
                except Exception:  # one bad request mustn't stop her listening until a restart
                    log.exception("Answering failed")
                    self.speaker.say("Sorry, something broke there. Try again.")
            self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS
            self.events("idle")

    def handle(self, command: str, greeting: bool = False, overheard: bool = False):
        if overheard:
            return self._handle_overheard(command)
        # Instant local commands (no model call).
        if not greeting:
            self.outcomes.heard(command, "written" if self._written else "voice")
            if turned := self.curiosity.heard(command):  # "not now", to something it brought up
                self.speaker.stop()
                if turned[0] == "later":
                    self.identity.unshare(turned[1])
                self._say(persona.pick(persona.LATER if turned[0] == "later" else persona.DULL))
                self.follow_until = 0
                return
            if _STOP.match(command):
                self.speaker.stop()
                self.follow_until = 0
                return
            if _RESET.search(command):
                self.brain.reset()
                self._say("Okay, starting a fresh conversation.")
                return
            if _AMBIENT_OFF.search(command):
                self.set_ambient(False)
                self._say("Okay, I'll only answer when you say my name.")
                return
            if _AMBIENT_ON.search(command):
                self.set_ambient(True)
                self._say("Okay. I'm listening all the time now, no need to say my name.")
                return
            if _EXPLORE.search(command):
                self._say("Gladly. I'll tell you if it turns into anything.")
                self.explore_now()
                return
            if _CURIOUS.search(command):
                self._say(self.curiosity.summary(), "curious")
                return
            if _OWN_OFF.search(command) or _OWN_ON.search(command):
                self.studio.set(not _OWN_OFF.search(command))
                self._say("Okay, I'll explore things in quiet moments." if self.studio.enabled
                          else "Okay. I'll stick to what we do together.")
                return
            if _STARTS_OFF.search(command) or _STARTS_ON.search(command):
                self.set_starts(not _STARTS_OFF.search(command))
                self._say("Okay, I'll speak up when I have something." if self.starts else "Okay. I'll wait for you to start.")
                return
            if _QUIET.search(command) and (answer := self._quiet_command(command)):
                self._say(answer)
                return
            if self.working and _WORK_STOP.search(command):
                self.stop_work()
                self._say("Stopping. I'll tell you what I'd changed so far.")
                return
            if _DRAFT_OFF.search(command):
                self.set_drafting(False)
                self._say("Okay, I won't type in your chats unless you ask.")
                return
            if _DRAFT_ON.search(command):
                self.set_drafting(True)
                self._say("Okay. When a chat needs a reply, I'll type a draft for you to check and send.")
                return
            if _COMMENT_OFF.search(command):
                self.set_commentary("off")
                self._say("Fine. I'll keep my observations to myself.")
                return
            if _COMMENT_MORE.search(command) or _COMMENT_ON.search(command):
                self.set_commentary("often" if _COMMENT_MORE.search(command) else "sometimes")
                self._say("All right, I'll speak up more." if self.commentary == "often" else "Okay, I'll chime in now and then.")
                return
            if _GESTURE.search(command) and _ON_OFF.search(command) and len(command.split()) <= 8:
                self._say(self.gestures.set(not _OFF.search(command)).capitalize() + ".")
                return
            if self._channel is None:
                self._chime()
            # Small talk and everyday commands run locally: no Claude call, no tokens.
            if small := persona.chat(command, self.heart):
                log.info("Small talk: %s -> %s", command, small[0])
                self.brain.memory.note(command, {"say": small[0]})
                self._aside = f"{self._aside} They said: {command} You said: {small[0]}".strip()[-500:]
                self.heart.from_mood(small[1])
                self._say(*small)
                return
            local = self.local.handle(command)
            if local is not None:
                self.events("acting", "local")
                if local:
                    self._say(local)
                else:
                    self.events("speech_done")
                return
        print("  thinking...")
        self.actions.new_request(command if not greeting else "")
        if not greeting and (felt := persona.sense(command)):  # it shows at once; Claude can add to it
            self.heart.feel(felt[0], felt[1], "what the user just told you")
            if felt[2]:
                self.events("express", felt[2])
        self.events("thinking")
        image, message = None, command
        if not greeting:
            image, message = self._context(command)
        try:
            reply, speech = self._ask(message, image, usage.CONVERSATION if self._written else usage.SPOKEN)
            self.outcomes.replied(len(reply["say"]), "written" if self._written else "voice")
            for _ in range(10):  # act, look again, act... (bounded)
                acts = reply["actions"]
                if acts:
                    self.events("acting", ", ".join(str(a.get("type")) for a in acts if isinstance(a, dict)))
                results = self.actions.run_all(acts) if acts else []
                speech.join()
                look = bool(reply.get("look")) or self.actions.wants_look
                if reply["say"].rstrip().endswith("?"):
                    self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS  # it asked you something
                    return
                if not acts:  # nothing was done, so there's nothing new to look at
                    return
                if not (look or (results and (reply["need_output"] or any(_PROBLEM.search(r) for r in results)))):
                    return
                self.events("thinking")
                shot = None
                if look:
                    time.sleep(0.6)  # let the screen settle
                    shot = screenshot_jpeg(max_width=1280)
                lines = ["[Action results]", *results] if results else []
                if self.desk.image:  # a page it asked to see
                    shot, self.desk.image = self.desk.image, None
                    lines.append("[The page is attached as a picture]")
                elif shot:
                    lines.append("[New screenshot of the screen attached]")
                lines.append("Reply in the same JSON format.")
                reply, speech = self._ask("\n".join(lines), shot, usage.VERIFYING)
            speech.join()
        except BrainError as exc:
            log.error("Brain error: %s", exc)
            self.events("error", str(exc))
            if isinstance(exc, LimitError):
                keep = not greeting and len(command.split()) > 2 and not _DO.match(command) and not VISION.search(command)
                if keep:
                    self._waiting = (*self._waiting[-2:], (f"{datetime.now():%H:%M}", command[:500], None))
            self._say(persona.offline(exc.back, keep) if isinstance(exc, LimitError) else
                      "Sorry, I couldn't reach Claude. Check that Claude Code is signed in.")
        finally:
            self.last_talk = time.monotonic()

    def _handle_overheard(self, text: str) -> bool:
        """Heard without "Claude": Claude decides whether it was meant for it. Returns True if it answered."""
        if limited():
            return False
        image, context = self._context(text)
        message = context.replace(text, _OVERHEARD.format(text=text.replace('"', "'")))
        try:
            reply = parse_reply(self.brain.ask(message, image=image, why=usage.OVERHEARD))
        except BrainError as exc:
            log.warning("Overheard check failed: %s", exc)
            return False
        say, acts = reply["say"].strip(), reply["actions"]
        if not say and not acts:
            log.info("  (not meant for me)")
            return False
        self.last_talk = time.monotonic()
        print(f"You (no wake word): {text}")
        self.events("heard", text)
        self.actions.new_request()
        if acts:
            self.events("acting", ", ".join(str(a.get("type")) for a in acts if isinstance(a, dict)))
        speech = threading.Thread(target=self._say, args=(say, str(reply.get("mood") or "")), daemon=True)
        if say:
            speech.start()
        if acts:
            self.actions.run_all(acts)
        if say:
            speech.join()
        return True

    def _context(self, command: str) -> tuple[bytes | None, str]:
        """What's on screen, attached to a request: always the window, usually a screenshot, and only what's new."""
        self.brain.prepare()
        s = self.screen.snapshot()
        context = f"[Screen: {s.app or 'desktop'} | {s.title[:120]}]"
        if (playing := now_playing()):
            context += f" [Now playing: {playing[:160]}]"
        context += self._dialogue()
        image = None
        if VISION.search(command):
            image = self._picture(max(1280, config.SHOT_WIDTH), always=True)
        elif config.SEE_ALWAYS and (_DO.match(command) or READS.search(command) or self._needs_picture(s)):
            image = self._picture(config.SHOT_WIDTH)  # to act on it, or when its text isn't enough
        elif config.SEE_ALWAYS:
            context += " [No screenshot this time: the screen text below is what's there. Use a look action if you need to see it]"
        if image or config.SEE_ALWAYS and "No screenshot" not in context:
            context += " [Screenshot attached]" if image else " [The screen is unchanged since the last screenshot]"
        if known := self.brain.memory.relevant(command):
            context += "\n[From your memory, possibly relevant: " + " | ".join(known) + "]"
        context += self.desk.context(command) + self.heart.recall(command) + self.heart.line() + self.day.line(time.monotonic())
        context += self._screen_text() + self._own_context() + f"\n[Now: {datetime.now():%A %d %B %Y, %H:%M}]"
        if not self._seen().get("together"):  # once a conversation: what you two share
            self._seen()["together"] = True
            context += self.together.context()
        if getattr(self, "_written", False):
            if not self._seen().get("chat"):
                self._seen()["chat"] = True
                context += self.chat.context()
            context += "\n[Written chat]"
        about, known = self.curiosity.recall(command, self._seen()["recalled"])
        if known:
            self._seen()["recalled"].append(about)
            context += f"\n[From your own investigations: {known}]"
        if self.working:
            context += f"\n[You're working on this in the background, not finished yet: {self.working}]"
        return image, f"{context}\n{command}"

    def _ask(self, message: str, image: bytes | None = None, why: str = usage.CONVERSATION):
        """Ask Claude. On the PC the reply is spoken while it is still being written,
        sentence by sentence. Returns (reply, the speaking thread)."""
        if self._channel is not None:
            shown = [0.0, 0]

            def live(raw: str) -> None:  # her words appear in the chat as she writes them, a few times a second
                got = partial_say(raw)
                now = time.monotonic()
                if got and len(got[0]) > shown[1] and (now - shown[0] > 0.12 or got[1]):
                    shown[:] = [now, len(got[0])]
                    self.chat.writing(got[0])

            try:
                reply = parse_reply(self.brain.ask(message, image=image, on_partial=live, why=why))
            finally:
                self.chat.live = ""
            speech = threading.Thread(target=self._say, args=(reply["say"], str(reply.get("mood") or "")),
                                      daemon=True)
            speech.start()
            return reply, speech
        stream = SayStream()
        speech = threading.Thread(target=self.speaker.say_parts, args=(stream,), daemon=True)
        speech.start()
        try:
            raw = self.brain.ask(message, image=image, on_partial=stream.feed, why=why)
        except BaseException:
            stream.finish("")
            raise
        reply = parse_reply(raw)
        stream.finish(reply["say"])
        return reply, speech

    # -- glancing at the screen on its own ------------------------------------------------------
    def _observe_loop(self) -> None:
        last_comment = time.monotonic() - 120  # first remark a couple of minutes after start at most
        scene, scene_since, commented, mood_seen = None, time.monotonic(), None, 0.0
        dull = 0  # glances in a row with nothing to say: each one makes the next wait longer
        been: dict = {}  # window -> when it last remarked on it
        remarked: collections.deque = collections.deque(maxlen=40)  # (when, the words of the screen) she remarked on
        glances: collections.deque[float] = collections.deque(maxlen=config.GLANCES_PER_HOUR)
        while not self._stopping.wait(3):
            try:
                if (observer := getattr(self, "observer", None)) is not None and observer.idle() > 900 and not observer.busy():
                    observer.reset()  # no glance for a while: give its memory back; it starts again when needed
                if self.paused:
                    continue
                now = time.monotonic()
                s = self.screen.snapshot()
                social = bool(SOCIAL.search(f"{s.app} {s.title}"))
                drafting = social and self.drafting
                if self.commentary == "off" and not drafting:
                    continue
                key = (s.app, _steady(s.title))
                if drafting:  # a new message in the same chat window counts as something new
                    key += (" ".join(t for t, _ in s.lines[-4:]),)
                if key != scene:
                    scene, scene_since = key, now
                gap = 45.0 if drafting else config.COMMENTARY_GAP.get(self.commentary, 240.0) * (1 + min(dull, 4))
                if drafting:
                    idle = idle_seconds()
                    if not 4 <= idle <= 120:
                        continue  # only while you're around, and never while you're typing
                if now - last_comment < gap or now - self.last_talk < 30 or now < self.follow_until:
                    continue
                if not s.app or _PRIVATE.search(f"{s.app} {s.title}") or _MEETING.search(f"{s.app} {s.title}"):
                    continue
                if s.full and s.kind == "game" or presenting(s.title):
                    continue
                if idle_seconds() > 300 and s.kind not in ("video", "music"):
                    continue  # nobody's there
                if not drafting and s.kind in ("code", "terminal", "chat", "reading", "browsing", "other") and idle_seconds() < 3:
                    continue  # typing or scrolling right now: not the moment
                new_scene = key != commented and now - scene_since >= (6 if drafting else 40) and now - been.get(key, -1e9) > 1800
                worried = s.mood == "worried" and s.mood_at > mood_seen
                long_stay = now - last_comment >= gap * (3 if s.kind in ("video", "music") else 10)
                talking = self.hearing is not None and self.hearing.last_heard > last_comment \
                    and now - self.hearing.last_heard < 15 and now - last_comment >= gap * 3
                if not (new_scene or worried or long_stay or talking):
                    continue
                if not drafting and len(glances) == glances.maxlen and now - glances[0] < 3600:
                    continue  # enough for this hour
                if limited() or self.brain.busy() or not self._busy.acquire(blocking=False):
                    continue
                try:
                    if not (drafting or worried):  # the same thing in another window, or the same page again: nothing new
                        try:
                            words = _gist(f"{s.title} {self.screen.screen_text(1500)} {self.hearing.recent(45) if self.hearing else ''}")
                        except Exception:
                            words = set()
                        if seen_before(words, (w for t, w in remarked if now - t < 7200)):
                            been[key], commented = now, key
                            log.info("Glance skipped: %s looks like something already remarked on", s.app)
                            continue
                        remarked.append((now, words))
                    last_comment, commented, mood_seen = now, key, s.mood_at
                    been = {k: t for k, t in been.items() if now - t < 1800} | {key: now}
                    if not drafting:
                        glances.append(now)
                    dull = 0 if self._glance(s, drafting) else dull + 1
                finally:
                    self._busy.release()
            except Exception:
                log.exception("Observer failed")

    def _may_hear(self) -> bool:
        """Listen to the PC's sound unless a call, meeting or private window is in front."""
        s = self.screen.snapshot()
        return not getattr(self, "paused", False) and not _MEETING.search(f"{s.app} {s.title}") and not _PRIVATE.search(f"{s.app} {s.title}")

    def _seen(self) -> dict:
        """What the conversation with Claude that's going on now has been shown of the screen."""
        brain = getattr(self, "_viewer", None) or self.brain
        name = getattr(brain, "name", "live")
        if not isinstance(self._sent.get(name), dict) or self._sent[name].get("conversation") != brain.conversation:
            self._sent[name] = {"conversation": brain.conversation, "lines": [], "picture": None, "width": 0, "recalled": []}
        return self._sent[name]

    def _picture(self, width: int, always: bool = False) -> bytes | None:
        """A screenshot for Claude; None if it looks the same as the one it already has (a picture costs the most by far)."""
        scale = SHOT_SCALE[0]
        shot, seen = screenshot_jpeg(max_width=width), self._seen()
        small = cv2.imdecode(np.frombuffer(shot, np.uint8), cv2.IMREAD_GRAYSCALE)
        if small is None:
            return shot
        small = cv2.resize(small, (96, 54), interpolation=cv2.INTER_AREA).astype(np.int16)
        if not always and seen["picture"] is not None and seen["width"] >= width and (abs(small - seen["picture"]) > 8).mean() < 0.004:
            SHOT_SCALE[0] = scale  # clicks are still measured on the earlier one
            return None
        seen.update(picture=small, width=width)
        return shot

    def _screen_text(self, limit: int = 2500) -> str:
        """Every bit of text on the whole screen, read on this PC, so small print isn't missed. Only lines Claude hasn't had."""
        try:
            lines = self.screen.screen_text(limit).splitlines()
        except Exception:
            log.exception("Reading the screen failed")
            return ""
        seen = self._seen()
        new = [x for x in lines if not any(x in old for old in seen["lines"])]
        seen["lines"] = [*seen["lines"][-2:], set(lines)]
        same = f" ({len(lines) - len(new)} more lines are as you've seen them)" if len(new) < len(lines) else ""
        if not new:
            return "\n[The text on the screen is as you've seen it]" if lines else ""
        return f"\n[Text on the whole screen, read by OCR, may have errors{same}]\n" + "\n".join(new) + "\n[End of screen text]"

    def _dialogue(self, seconds: float = 45.0) -> str:
        """What the video or clip playing has been saying, heard from the PC's own sound."""
        if self.hearing is None or not (said := self.hearing.recent(seconds)):
            return ""
        return f"\n[Heard from what's playing on the PC, last {int(seconds)} s (auto-transcribed, may have errors)]: {said[-900:]}"

    def _needs_picture(self, s, drafting: bool = False) -> bool:
        """Does a remark on this screen need the picture, or does its text say it all? A picture costs the most."""
        if drafting or s.mood == "worried" or s.kind in ("video", "game", "other"):
            return True
        try:
            text = self.screen.screen_text(1500)
        except Exception:
            return True
        return len(text.strip()) < 300  # little to read: pictures, a design, a map, a viewer

    def _glance(self, s, drafting: bool = False) -> bool:
        """Look at the screen and maybe say something; False if there was nothing to say."""
        brain = self._viewer = getattr(self, "observer", None) or self.brain
        try:
            return self._look_and_say(s, drafting, brain)
        finally:
            self._viewer = None

    def _look_and_say(self, s, drafting: bool, brain) -> bool:
        brain.prepare()
        context = f"[Screen: {s.app or 'desktop'} | {s.title[:120]}]"
        if (playing := now_playing()):
            context += f" [Now playing: {playing[:160]}]"
        context += self._hands_tag() + self._dialogue()
        context += self._screen_text(1500)
        if s.mood == "worried" and s.mood_text:
            context += f" [Looks like a problem on screen: {s.mood_text[:120]}]"
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        self._unasked = True
        try:
            chat = ("The user wants you to be chatty: usually say something." if self.commentary == "often" else
                    "Most glances need no comment; speak only if it's worth it.")
            image = self._picture(config.SHOT_WIDTH if drafting else config.GLANCE_WIDTH) if self._needs_picture(s, drafting) else None
            if image is None and not drafting:
                context += " [No screenshot: the window title and the screen text above are what's there]"
            raw = brain.ask(_OBSERVE.format(context=context, chattiness=chat) + (_DRAFT_NOTE if drafting else ""),
                                 timeout=60, image=image, why=usage.SCREEN)
        except BrainError as exc:
            log.warning("Glance failed: %s", exc)
            return False
        finally:
            self._unasked = False
        reply = parse_reply(raw)
        say = reply["say"].strip()
        draft = str(reply.get("draft") or "").strip()
        log.info("Glanced at %s: %s%s", s.app, say or "(nothing to say)", " [drafted a reply]" if draft else "")
        if draft and drafting and self.drafting:
            # still the same window, you're still there, and not typing yourself right now
            if ctypes.windll.user32.GetForegroundWindow() == hwnd and 2 <= idle_seconds() <= 120 \
                    and self.actions.in_social():
                self.events("acting", "draft")
                self.actions.type_draft(draft)
                self.speaker.say(say or "Drafted a reply. Edit it and send if you like.", str(reply.get("mood") or ""))
                self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS
                self.events("idle")
            return True
        self._own_moves(reply)
        if self.commentary == "off":
            return False
        if say and say.upper().strip(".") not in ("SKIP", "NOTHING", "NONE") and self.commentary != "off" \
                and time.monotonic() - self.last_talk > 20 and self._fresh(say):
            self._out(say, str(reply.get("mood") or ""), "glance", what="screen remark")
            if brain is not self.brain:  # so the conversation you talk in knows what she said
                self._said_alone = f"{self._said_alone} {say}".strip()[-1200:]
            self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS  # answer without saying "Claude"
            self.events("idle")
            return True
        return False

    def close(self) -> None:
        self._stopping.set()
        self.heart.save(now=True)
        self.session.close()  # first, in case Windows doesn't wait for the rest
        self.gestures.stop()
        self.screen.stop()
        self.routine.close()
        self.studio.close()
        self.stop_work()
        self.brain.close()
        self.observer.close()


def _dpi_aware() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()


def main() -> int:
    logging.basicConfig(
        filename=config.LOG_FILE,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        encoding="utf-8",
    )
    _dpi_aware()
    try:
        assistant = Assistant()
    except BrainError as exc:
        print(exc)
        return 1
    try:
        assistant.run()
    except KeyboardInterrupt:
        print("\nBye.")
    finally:
        assistant.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
