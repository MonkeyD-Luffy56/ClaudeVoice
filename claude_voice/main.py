"""Claude Voice: say "Claude, ..." and it answers out loud and can control the PC."""

from __future__ import annotations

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

from . import config
from .actions import SOCIAL, Actions
from .audio import Listener
from .brain import Brain, BrainError, parse_reply
from .gestures import Gestures
from . import persona
from .local_commands import READS, VISION, LocalCommands
from .hearing import PlaybackHearing
from .screen import PRIVATE as _PRIVATE, ScreenWatcher, _steady, idle_seconds, now_playing, screenshot_jpeg
from .roman import romanize
from .speech import SayStream, Speaker, Transcriber, strip_tags

log = logging.getLogger("claude_voice")

_WAKE = re.compile(
    r"^\W*(?:(?:hey|hi|hello|ok|okay|yo|oh)\W+)?"
    r"(?:claude|claud|clod|clyde|klaud|klaude|clawed|clawd)\b\W*(?P<rest>.*)$",
    re.I | re.S,
)
# "Claude" anywhere in a sentence ("ok so Claude, open..."; "open Spotify, Claude"), and the
# usual mishearings. "cloud" only counts at the start, so "upload it to the cloud" doesn't wake it.
_WAKE_ANY = re.compile(
    r"(?:\b(?:hey|hi|hello|ok|okay|yo|oh)\W+)?\b(?:claude|claud|klaud|klaude|clawed|clawd|clod|clyde)\b\W*(?P<rest>.*)$",
    re.I | re.S,
)
_WAKE_DEV = re.compile(r"(?:à¤¹à¥‡\s+|à¤“à¤•à¥‡\s+)?(?:à¤•à¥à¤²à¥‰à¤¡|à¤•à¥à¤²à¤¾à¤‰à¤¡|à¤•à¥à¤²à¥‹à¤¡|à¤•à¥à¤²à¥Œà¤¡|à¤•à¥à¤²à¤¾à¤¡|à¤•à¥à¤²à¥‰à¤‰à¤¡)[\s,.!?à¥¤]*(?P<rest>.*)$", re.S)
_WAKE_CLOUD = re.compile(r"^\W*(?:(?:hey|hi|hello|ok|okay|yo|oh)\W+)?(?:cloud|claro|clode|klod|clowd|klaud|claudia)\b\W*(?P<rest>.*)$", re.I | re.S)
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
_DRAFT_OFF = re.compile(r"\b(stop|don'?t|no more|quit) (drafting|typing (in|into) my (chats?|messages))\b", re.I)
_DRAFT_ON = re.compile(r"\b(start|resume|turn on) drafting\b|\bdraft (my )?replies\b", re.I)
_MEETING = re.compile(r"zoom meeting|\bzoom\b.*meeting|microsoft teams|\bmeet\b.*google|google meet|webex|"
                      r"skype|discord.*(voice|call)|\bcall with\b|facetime", re.I)
_OBSERVE = (
    "[Observation: the user did NOT ask you anything. You are glancing at their screen on your own, "
    "like a friend sitting next to them. Screenshot attached.]\n{context}\n"
    "{chattiness} Put ONE short line in \"say\" (at most 20 words): a reaction to what they're watching (the cast, a character, a contestant, a scene: with a real opinion or feeling), "
    "reading, playing or writing, a joke, a fun fact about it, a useful tip, a heads-up about a problem you can "
    "see, a nosy question, or whatever's on your mind (a show or video you want to watch with them, a hot take). Refer to specifics you can see. Language: if something is playing, use the rule from your instructions (Hindi content: Hindi; English content: "
    "a Hindi-English mix); otherwise the language they usually use with you "
    "(English, Hindi or Marathi); never mention these rules or which language you're using, just talk. Do not repeat or rephrase anything you said earlier. If there's truly nothing, "
    "reply with \"say\": \"\". Never propose actions here."
)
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
        self.brain = Brain(config.MODEL, config.PROMPT_FILE, config.ROOT, config.LOG_FILE, config.CONTEXT_IDLE_RESET,
                           config.MEMORY_FILE)
        self.brain.keep_warm()
        self.gestures = Gestures(config.HAND_MODEL, config.CAMERA_INDEX, self._say_async)
        self.actions = Actions(self.confirm, self.gestures.set, screen=self.screen)
        self.local = LocalCommands(self.actions, self.screen, self.confirm, config.CONTACTS_FILE,
                                   config.COUNTRY_CODE, lambda trick: self.events("trick", trick))
        self.follow_until = 0.0
        self.paused = False
        self._stopping = threading.Event()
        self._busy = threading.Lock()  # one request at a time, from the mic or the phone
        self._channel = None  # set while a phone request runs: replies and questions go there
        self.last_talk = time.monotonic()  # last time the user and Claude talked
        self.drafting = bool(config.setting("drafts", True))  # type suggested replies in chats
        self.commentary = str(config.setting("commentary", config.COMMENTARY_DEFAULT))
        self.ambient = bool(config.setting("ambient", False))  # respond without the wake word
        self.last_overheard = 0.0
        if self.commentary not in ("off", "sometimes", "often"):
            self.commentary = "sometimes"

    # -- controls for the app ----------------------------------------------------
    def listen_now(self) -> None:
        """Listen for a request without needing the wake word."""
        self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS
        self.events("listening")
        threading.Thread(target=self._chime, daemon=True).start()

    def typed(self, text: str) -> None:
        """A request typed in the type box: handled like speech, answered out loud."""
        text = " ".join(str(text).split())
        if not text:
            return

        def run() -> None:
            self.speaker.stop()  # typing over it interrupts, like talking does
            with self._busy:
                log.info("Typed: %s", text)
                self.last_talk = time.monotonic()
                self.events("heard", text)
                if _QUIT.match(text):
                    self._say("I'm not going anywhere. Use Quit in my menu if you really want me gone.")
                else:
                    self.handle(text)
                self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS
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
        if not (_ADDRESSED.match(text) or text.rstrip().endswith("?") or re.search(r"\byou(r)?\b", text, re.I)):
            return False
        if self.hearing is not None and _echoes(text, self.hearing.recent(20)):
            return False  # the mic heard the video, not you
        now = time.monotonic()
        playing = now_playing() or ""
        if "playing" in playing:  # a video or song is on: it may be the TV talking
            if not _ADDRESSED.match(text) or words > 15 or now - self.last_overheard < 20:
                return False
        elif now - self.last_overheard < 6:
            return False
        self.last_overheard = now
        return True

    def set_drafting(self, on: bool) -> None:
        self.drafting = on
        config.save_setting("drafts", on)

    def set_commentary(self, mode: str) -> None:
        self.commentary = mode
        config.save_setting("commentary", mode)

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
        if self.paused or self.commentary != "often" or now - self.last_talk < 25 or now < self.follow_until \
                or self.brain.busy() or self._channel is not None or not self._busy.acquire(blocking=False):
            return False
        try:
            self.speaker.say(text, "playful")
        finally:
            self._busy.release()
        return True

    def _say_async(self, text: str) -> None:
        threading.Thread(target=self.speaker.say, args=(text,), daemon=True).start()

    def _greet(self) -> None:
        """Say hello once the natural voice is loaded (up to a minute), so it starts in its usual voice."""
        natural, start = self.speaker.natural, time.monotonic()
        while natural is not None and not natural.ready and time.monotonic() - start < 60:
            time.sleep(0.5)
        while self.brain.busy() and time.monotonic() - start < 10:  # still starting Claude Code
            time.sleep(0.2)
        if not self.brain.busy() and not self._busy.locked():
            self.speaker.say(persona.greeting())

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

    def confirm(self, question: str) -> bool:
        """Ask a yes/no question out loud (or on the phone); anything but a clear yes means no."""
        if self._channel is not None:
            return self._channel.confirm(question)
        self.listener.clear()
        self.speaker.say(question)
        deadline = time.monotonic() + config.CONFIRM_SECONDS
        while (left := deadline - time.monotonic()) > 0:
            try:
                audio = self.listener.utterances.get(timeout=left)
            except queue.Empty:
                break
            text = self.stt(audio)
            if not text:
                continue
            print(f"  You: {text}")
            return bool(_YES.search(text)) and not _NO.search(text)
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
        print('Say "Claude" and your request. Say "Claude, goodbye" or press Ctrl+C to quit.\n')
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
                    text = better if woke is None else f"Claude, {better}"
                    command = better
            if overheard:
                log.info("Overheard: %s", text)
                with self._busy:
                    spoke = self.handle(command, overheard=True)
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
                self.speaker.say("Goodbye.")
                self.events("quit")
                return
            with self._busy:
                self.handle(command)
            self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS
            self.events("idle")

    def handle(self, command: str, greeting: bool = False, overheard: bool = False):
        if overheard:
            return self._handle_overheard(command)
        # Instant local commands (no model call).
        if not greeting:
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
                self._say("Okay, I'll only answer when you say Claude.")
                return
            if _AMBIENT_ON.search(command):
                self.set_ambient(True)
                self._say("Okay. I'm listening all the time now, no need to say my name.")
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
                self._say("Noted. I'll speak up more." if self.commentary == "often" else "Okay, I'll chime in now and then.")
                return
            if _GESTURE.search(command) and _ON_OFF.search(command) and len(command.split()) <= 8:
                self._say(self.gestures.set(not _OFF.search(command)).capitalize() + ".")
                return
            if self._channel is None:
                self._chime()
            # Everyday commands run locally: no Claude call, no tokens.
            local = self.local.handle(command)
            if local is not None:
                self.events("acting", "local")
                if local:
                    self._say(local)
                else:
                    self.events("speech_done")
                return
        print("  thinking...")
        self.actions.new_request()
        self.events("thinking")
        image, message = None, command
        if not greeting:
            image, message = self._context(command)
        try:
            reply, speech = self._ask(message, image)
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
                if shot:
                    lines.append("[New screenshot of the screen attached]")
                lines.append("Reply in the same JSON format.")
                reply, speech = self._ask("\n".join(lines), shot)
            speech.join()
        except BrainError as exc:
            log.error("Brain error: %s", exc)
            self.events("error", str(exc))
            self._say("Sorry, I couldn't reach Claude. Check that Claude Code is signed in.")
        finally:
            self.last_talk = time.monotonic()

    def _handle_overheard(self, text: str) -> bool:
        """Heard without "Claude": Claude decides whether it was meant for it. Returns True if it answered."""
        image, context = self._context(text)
        message = context.replace(text, _OVERHEARD.format(text=text.replace('"', "'")))
        try:
            reply = parse_reply(self.brain.ask(message, image=image))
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
        """What's on screen, attached to a request: always the window, usually a screenshot."""
        s = self.screen.snapshot()
        context = f"[Screen: {s.app or 'desktop'} | {s.title[:120]}]"
        if (playing := now_playing()):
            context += f" [Now playing: {playing[:160]}]"
        context += self._dialogue()
        image = None
        if VISION.search(command):
            image = screenshot_jpeg(max_width=max(1280, config.SHOT_WIDTH))
        elif config.SEE_ALWAYS:
            image = screenshot_jpeg(max_width=config.SHOT_WIDTH)
        if image:
            context += " [Screenshot attached]"
        context += self._screen_text()
        return image, f"{context}\n{command}"

    def _ask(self, message: str, image: bytes | None = None):
        """Ask Claude. On the PC the reply is spoken while it is still being written,
        sentence by sentence. Returns (reply, the speaking thread)."""
        if self._channel is not None:
            reply = parse_reply(self.brain.ask(message, image=image))
            speech = threading.Thread(target=self._say, args=(reply["say"], str(reply.get("mood") or "")),
                                      daemon=True)
            speech.start()
            return reply, speech
        stream = SayStream()
        speech = threading.Thread(target=self.speaker.say_parts, args=(stream,), daemon=True)
        speech.start()
        try:
            raw = self.brain.ask(message, image=image, on_partial=stream.feed)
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
        while not self._stopping.wait(3):
            try:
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
                gap = 45.0 if drafting else config.COMMENTARY_GAP.get(self.commentary, 240.0)
                if drafting:
                    idle = idle_seconds()
                    if not 4 <= idle <= 120:
                        continue  # only while you're around, and never while you're typing
                if now - last_comment < gap or now - self.last_talk < 30 or now < self.follow_until:
                    continue
                if not s.app or _PRIVATE.search(f"{s.app} {s.title}") or _MEETING.search(f"{s.app} {s.title}"):
                    continue
                if s.full and s.kind == "game":
                    continue
                if idle_seconds() > 300 and s.kind not in ("video", "music"):
                    continue  # nobody's there
                new_scene = key != commented and now - scene_since >= (6 if drafting else 12)
                worried = s.mood == "worried" and s.mood_at > mood_seen
                long_stay = now - last_comment >= gap * 3
                talking = self.hearing is not None and self.hearing.last_heard > last_comment \
                    and now - self.hearing.last_heard < 15 and now - last_comment >= gap
                if not (new_scene or worried or long_stay or talking):
                    continue
                if self.brain.busy() or not self._busy.acquire(blocking=False):
                    continue
                try:
                    last_comment, commented, mood_seen = now, key, s.mood_at
                    self._glance(s, drafting)
                finally:
                    self._busy.release()
            except Exception:
                log.exception("Observer failed")

    def _may_hear(self) -> bool:
        """Listen to the PC's sound unless a call, meeting or private window is in front."""
        s = self.screen.snapshot()
        return not getattr(self, "paused", False) and not _MEETING.search(f"{s.app} {s.title}") and not _PRIVATE.search(f"{s.app} {s.title}")

    def _screen_text(self) -> str:
        """Every bit of text on the whole screen, read on this PC, so small print isn't missed."""
        try:
            text = self.screen.screen_text()
        except Exception:
            log.exception("Reading the screen failed")
            return ""
        return f"\n[All text on the whole screen, read by OCR (may have errors)]\n{text}\n[End of screen text]" if text else ""

    def _dialogue(self, seconds: float = 45.0) -> str:
        """What the video or clip playing has been saying, heard from the PC's own sound."""
        if self.hearing is None or not (said := self.hearing.recent(seconds)):
            return ""
        return f"\n[Heard from what's playing on the PC, last {int(seconds)} s (auto-transcribed, may have errors)]: {said[-900:]}"

    def _glance(self, s, drafting: bool = False) -> None:
        context = f"[Screen: {s.app or 'desktop'} | {s.title[:120]}]"
        if (playing := now_playing()):
            context += f" [Now playing: {playing[:160]}]"
        context += self._dialogue()
        context += self._screen_text()
        if s.mood == "worried" and s.mood_text:
            context += f" [Looks like a problem on screen: {s.mood_text[:120]}]"
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        try:
            chat = ("The user wants you to be chatty: usually say something." if self.commentary == "often" else
                    "Most glances need no comment; speak only if it's worth it.")
            raw = self.brain.ask(_OBSERVE.format(context=context, chattiness=chat) + (_DRAFT_NOTE if drafting else ""),
                                 timeout=60,
                                 image=screenshot_jpeg(max_width=config.SHOT_WIDTH))
        except BrainError as exc:
            log.warning("Glance failed: %s", exc)
            return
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
            return
        if self.commentary == "off":
            return
        if say and say.upper().strip(".") not in ("SKIP", "NOTHING", "NONE") and self.commentary != "off" \
                and time.monotonic() - self.last_talk > 20:
            self.speaker.say(say, str(reply.get("mood") or ""))
            self.follow_until = time.monotonic() + config.FOLLOW_UP_SECONDS  # answer without saying "Claude"
            self.events("idle")

    def close(self) -> None:
        self.gestures.stop()
        self.screen.stop()
        self.brain.close()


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
