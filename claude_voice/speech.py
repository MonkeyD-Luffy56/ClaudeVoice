"""Speech-to-text (faster-whisper, local) and text-to-speech (Edge neural voice, offline fallback)."""

from __future__ import annotations

import asyncio
import collections
import json
import logging
import os
import queue
import random
import re
import shutil
import subprocess
import tempfile
import threading
import time

import numpy as np

from . import config, perf, voices
from .roman import romanize

log = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Things Whisper tends to "hear" in silence or noise.
_HALLUCINATIONS = {
    "", "you", "thank you", "thanks", "thank you for watching", "thanks for watching",
    "bye", "okay", "oh", "uh", "um", "hmm", "so",
    "धनयवद", "शकरिय", "धन्यवाद", "शुक्रिया", "हम", "ठक ह",
}


# A word or short phrase repeated 4+ times in a row: a recognition glitch, keep it once
_REPEAT = re.compile(r"\b(\w+(?:\W+\w+){0,3}?)(?:[\s,.!?।-]+\1\b){3,}[\s,.!?।]*", re.I)


class Transcriber:
    """Two-stage local speech recognition (faster-whisper, CPU).

    Stage 1 (fast model, ~0.5 s) hears every utterance and spots the wake word; it is
    primed with "Hey Juniper." which makes it catch the name reliably, even with an
    Indian-English accent, without inventing speech from noise. Stage 2 (accurate model,
    ~1.6 s) re-listens when stage 1 was unsure or the request needs exact words.
    """

    PROMPT = "Hey Juniper."

    def __init__(self, model_name: str, accurate_name: str = "", vocabulary=lambda: []) -> None:
        # between sounds its threads should sleep, not spin waiting for more (half the processor time)
        os.environ.setdefault("KMP_BLOCKTIME", "0")
        from faster_whisper import WhisperModel

        self._Model = WhisperModel
        self.parked, self.used = False, time.monotonic()
        self.multi = model_name == "auto" or not model_name.endswith(".en")  # Hindi, Marathi and English
        self.last_lang = "en"
        if model_name == "auto":
            model_name, accurate_name = self._best_model(WhisperModel), ""
        else:
            self.model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=perf.threads())
        self.accurate_name = accurate_name
        self.accurate = None
        self.vocabulary = vocabulary  # extra words to listen for: app and contact names
        self.last_conf = 0.0  # lowest segment log-probability of the last stage-1 result
        self._lock = threading.Lock()  # the mic loop and the phone app share the models
        self._encode_once(self.model)
        self._media_lang: dict[str, float] = {}  # running language guess for what the PC plays
        if accurate_name and accurate_name != model_name:
            threading.Thread(target=self._load_accurate, name="stt-load", daemon=True).start()

    def _best_model(self, WhisperModel) -> str:
        """The multilingual large-v3-turbo on the graphics card (about 0.6 s a sentence), or the
        multilingual small model on the CPU when there's no usable GPU."""
        if config.LIGHT:
            self.model = WhisperModel("base", device="cpu", compute_type="int8", cpu_threads=perf.threads())
            log.info("Speech recognition: base on the CPU (light mode)")
            return "base"
        try:
            import glob
            import sys

            for d in glob.glob(os.path.join(sys.prefix, "Lib", "site-packages", "nvidia", "*", "bin")):
                os.add_dll_directory(d)
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
            self.model = WhisperModel("large-v3-turbo", device="cuda", compute_type="int8_float16")  # half the memory of float16
            self.model.transcribe(np.zeros(16000, np.float32), language="en")  # load the GPU libraries now
            log.info("Speech recognition: large-v3-turbo on the GPU (English, Hindi, Marathi)")
            return "large-v3-turbo"
        except Exception as exc:
            log.warning("GPU speech recognition unavailable (%s); using small on the CPU", exc)
            self.model = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=perf.threads())
            return "small"

    def rest(self, unused: float) -> None:
        """Nothing heard for a while: park the model in normal memory, which frees the graphics card.
        Getting it back takes about 0.2 s, at the next sound that could be speech."""
        if self.parked or self.model.model.device != "cuda" or time.monotonic() - self.used < unused:
            return
        if self._lock.acquire(blocking=False):
            try:
                self.model.model.unload_model(to_cpu=True)
                self.parked = True
                log.info("Speech model parked; the graphics card's memory is free")
            finally:
                self._lock.release()

    def _unpark(self) -> None:
        """Call with the lock held, before using the model."""
        self.used = time.monotonic()
        if self.parked:
            self.model.model.load_model()
            self.parked = False
            log.info("Speech model back on the graphics card (%.2f s)", time.monotonic() - self.used)

    @staticmethod
    def _encode_once(model) -> None:
        """Guessing the language and writing the words both start with the same slow step over the
        same sound: keep its last result, so it runs once."""
        encode, last = model.encode, [None, None]

        def once(features: np.ndarray):
            if last[0] is None or not np.array_equal(last[0], features):
                last[:] = features.copy(), encode(features)
            return last[1]

        model.encode = once

    @staticmethod
    def _limits(model, audio: np.ndarray) -> dict:
        """Unclear sounds can send the model into writing hundreds of made-up words, several times over:
        10 seconds of work for a one-second mumble. Allow only as many as fit in a short clip."""
        most = 30 + int(40 * len(audio) / 16000)
        out = {"max_new_tokens": most} if most < 200 else {}  # longer speech: the model's own limit
        if model.model.device == "cpu":
            out["best_of"] = 1  # one second try, not five at once
        return out

    @staticmethod
    def _languages(model, audio: np.ndarray) -> dict[str, float]:
        """How likely each language is."""
        # without the last frame, exactly as transcribe() will pass it on
        return dict(model.detect_language(features=model.feature_extractor(audio)[..., :-1])[2])

    def _load_accurate(self) -> None:
        try:
            self.accurate = self._Model(self.accurate_name, device="cpu", compute_type="int8",
                                         cpu_threads=perf.threads())
            log.info("Accurate speech model ready (%s)", self.accurate_name)
        except Exception:
            log.exception("Could not load %s; using the fast model only", self.accurate_name)

    @staticmethod
    def prepare(audio: np.ndarray) -> np.ndarray:
        """Remove rumble/DC and level the volume so quiet or distant speech is heard."""
        a = audio.astype(np.float32) - float(np.mean(audio))
        # high-pass around 100 Hz (fans, hum, desk bumps): subtract a 10 ms moving average
        out = (a - np.convolve(a, np.full(160, 1 / 160, np.float32), mode="same")).astype(np.float32) if len(a) > 320 else a
        peak = float(np.max(np.abs(out))) if len(out) else 0.0
        if peak > 0.004:
            out *= min(0.9 / peak, 30.0)
        return out

    def _run(self, model, audio: np.ndarray, beam: int, prompt: bool = True) -> tuple[str, float]:
        with self._lock:
            self._unpark()
            return self._transcribe(model, audio, beam, prompt)

    def _transcribe(self, model, audio: np.ndarray, beam: int, prompt: bool) -> tuple[str, float]:
        words = [w for w in self.vocabulary() if w][:40]
        language = "en"
        if self.multi:
            # Guess the language once, but only among the three you speak (no second full pass)
            chance = self._languages(model, audio)
            language = max(("en", "hi", "mr"), key=lambda lang: chance.get(lang, 0.0))
            self.last_lang = language
        segments, info = model.transcribe(
            audio,
            language=language,
            beam_size=beam,
            vad_filter=False,  # the mic listener already cut out just the speech
            without_timestamps=True,
            condition_on_previous_text=False,
            initial_prompt=self.PROMPT if prompt and not self.multi else None,
            hotwords=", ".join(["Juniper", "Claude"] + words),
            temperature=[0.0, 0.4],
            **self._limits(model, audio),
        )
        kept, conf = [], 0.0
        for seg in segments:
            if seg.no_speech_prob < 0.6 and seg.avg_logprob > -1.0:
                kept.append(seg.text.strip())
                conf = min(conf, seg.avg_logprob)
        text = " ".join(_REPEAT.sub(r"\1 ", " ".join(kept)).split())  # "Claude, Claude, Claude..." glitch -> "Claude"
        plain =re.sub(r"[^\w ]", "", text.lower()).strip()
        if plain in _HALLUCINATIONS or plain in ("hey claude", "hey juniper") and conf < -0.6:
            return "", 0.0
        return text, conf

    def _maybe_speech(self, audio: np.ndarray) -> bool:
        """A few milliseconds' check that throws out clicks and hiss before the slow model hears them.
        Only for the CPU, and only when there's clearly no voice: quiet speech must get through."""
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        if self.model.model.device != "cpu":
            return True
        return bool(get_speech_timestamps(audio, VadOptions(threshold=0.1, neg_threshold=0.05, min_speech_duration_ms=0)))

    def __call__(self, audio: np.ndarray) -> str:
        audio = self.prepare(audio)
        if not self._maybe_speech(audio):
            self.last_conf = 0.0
            return ""
        text, self.last_conf = self._run(self.model, audio, beam=1)
        return text

    def media(self, audio: np.ndarray) -> str:
        """Dialogue from a video or clip the PC is playing (sound captured from the speakers).
        Waits its turn behind your own commands and gives up rather than hold them up."""
        from faster_whisper.vad import collect_chunks, get_speech_timestamps

        if not self._lock.acquire(timeout=2):
            return ""
        try:
            model = self.model
            audio = self.prepare(audio)
            speech = get_speech_timestamps(audio)  # quick check: skip music and silence
            if not speech:
                return ""
            audio = np.concatenate(collect_chunks(audio, speech)[0])
            self._unpark()
            language = "en"
            if self.multi:
                chance = self._languages(model, audio)
                chance["hi"] = chance.get("hi", 0.0) + chance.pop("ur", 0.0)  # spoken Hindi often reads as Urdu
                # a show stays in one language: average the guess over the last few pieces
                for lang, p in chance.items():
                    self._media_lang[lang] = 0.5 * self._media_lang.get(lang, 0.0) + 0.5 * p
                avg = self._media_lang
                best = max(avg, key=avg.get)
                # mostly English, Hindi or Marathi; another language only when it's clearly that
                language = best if avg[best] > 0.6 else max(("en", "hi", "mr"), key=lambda lang: avg.get(lang, 0.0))
            segments, _ = model.transcribe(
                audio, language=language, beam_size=1, vad_filter=False,
                without_timestamps=True, condition_on_previous_text=False, temperature=[0.0, 0.4],
                **self._limits(model, audio),
            )
            kept = [s.text.strip() for s in segments if s.no_speech_prob < 0.5 and s.avg_logprob > -0.9]
        except Exception:
            log.exception("Couldn't transcribe the PC's sound")
            return ""
        finally:
            self._lock.release()
        text = " ".join(_REPEAT.sub(r"\1 ", " ".join(kept)).split())
        if re.sub(r"[^\w ]", "", text.lower()).strip() in _HALLUCINATIONS:
            return ""
        return text

    def refine(self, audio: np.ndarray) -> str:
        """Listen again with the accurate model (falls back to the fast one with a wider beam)."""
        model = self.accurate or self.model
        text, _ = self._run(model, self.prepare(audio), beam=5 if model is self.model else 3, prompt=model is self.model)
        return text


# How each mood colours the voice: (rate %, pitch Hz, volume %), added to the base rate.
MOODS = {
    "neutral": (0, 0, 0), "happy": (5, 6, 4), "excited": (12, 12, 10), "playful": (5, 7, 3),
    "calm": (-5, -2, -6), "sad": (-14, -9, -12), "sympathetic": (-9, -4, -8), "serious": (-3, -5, 0),
    "surprised": (9, 11, 8), "annoyed": (3, -4, 6), "sleepy": (-16, -7, -14), "nervous": (9, 4, -6),
    "proud": (4, 3, 6), "curious": (6, 5, 2),
    "amused": (6, 5, 3), "confused": (-3, 4, -2), "thinking": (-3, -1, -2), "analysing": (1, -1, 0),
    "focused": (0, -2, 0), "disagreeing": (3, -2, 3), "skeptical": (-2, -2, 0),
}


def prosody(text: str, mood: str, base_rate: int) -> tuple[str, str, str]:
    """rate, pitch and volume strings for one sentence: the mood, the punctuation
    (excited !, rising ?, trailing ...) and a little random wobble, like a person."""
    r, p, v = MOODS.get(mood or "neutral", (0, 0, 0))
    t = text.rstrip()
    if t.endswith("!"):
        r, p, v = r + 3, p + 4, v + 3
    elif t.endswith("?"):
        p += 3
    elif t.endswith(("...", "\u2026")):
        r -= 6
    if len(t.split()) <= 3:  # short interjections ("Oh nice.", "Hmm.") are said a bit slower
        r -= 4
    r += base_rate + random.randint(-2, 2)
    p += random.randint(-2, 2)
    return f"{r:+d}%", f"{p:+d}Hz", f"{v:+d}%"


_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
# Words only one of the two languages uses; the side with more of them wins.
_MARATHI = {"आहे", "आहेत", "आहेस", "नाही", "नाहीत", "काय", "मला", "तुला", "तुम्हाला", "आम्ही", "आपण", "आणि", "पण",
            "कसं", "कसा", "कशी", "कुठे", "केव्हा", "होतं", "होता", "होती", "झालं", "झाला", "झाली", "बघ", "बघा", "सांग",
            "सांगा", "उघड", "लाव", "मी", "तू", "ती", "हे", "ते", "आता", "खूप", "छान", "म्हणजे", "नको", "हवं", "करतो",
            "करू", "चल", "बरं", "कारण", "माझं", "माझा", "माझी", "तुझं", "तुझा", "बघतो", "माहित", "घे", "जायचं", "असेल"}
_HINDI = {"है", "हैं", "हूँ", "हूं", "नहीं", "क्या", "मुझे", "तुम्हें", "आप", "और", "लेकिन", "कैसे", "कहाँ", "कब",
          "था", "थी", "थे", "गया", "गई", "रहा", "रही", "रहे", "मैं", "हम", "यह", "ये", "वो", "वह", "अब", "बहुत",
          "अच्छा", "मत", "चाहिए", "करो", "कर", "को", "से", "में", "का", "की", "के", "पर", "भी", "तो", "हो", "दो"}


def voice_for(text: str, english_voice: str) -> str:
    """Devanagari text gets a Hindi or Marathi voice; everything else the English one."""
    if not _DEVANAGARI.search(text):
        return english_voice
    from . import config

    words = re.findall(r"[ऀ-ॿ]+", text)
    mr = sum(w in _MARATHI for w in words) - sum(w in _HINDI for w in words)
    return config.VOICE_MR if mr > 0 else config.VOICE_HI


def _clean(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"[*_#`>|~]", "", text)
    text = re.sub(r"https?://\S+", "a link", text)
    return re.sub(r"\s+", " ", text).strip()


TAGS = re.compile(r"\s*\[(laugh|laughs|chuckle|chuckles|sigh|sighs|gasp|gasps|groan|cough|sniff|clear throat|shush)\]",
                  re.I)


def strip_tags(text: str) -> str:
    """Remove voice sound tags like [laugh] (for subtitles, the phone and other voices)."""
    return re.sub(r"\s{2,}", " ", TAGS.sub("", text)).strip()


class NaturalVoice:
    """The offline English voice, in a child process: a Kokoro blend on the CPU (kokoro_worker.py)
    or Chatterbox Turbo on the GPU (tts_worker.py).
    Requests are answered in order, so each gets a queue that a reader thread fills."""

    def __init__(self, voice: dict) -> None:
        folder = config.ROOT / "claude_voice"
        self.voice = voice  # see voices.current()
        self.kokoro = voice["preset"] != voices.CHATTERBOX
        if self.kokoro:
            self.python, self.script = config.KOKORO_PYTHON, folder / "kokoro_worker.py"
            self.args = [str(config.KOKORO_DIR), str(perf.threads())]
        else:
            self.python, self.script = config.CHATTERBOX_PYTHON, folder / "tts_worker.py"
            self.args = [str(config.VOICE_SEMITONES), str(config.VOICE_FORMANT)]
        self.closed = False
        self.ready = False
        self.resting = False  # its process is stopped until you are back
        self.used = time.monotonic()
        self._proc: subprocess.Popen | None = None
        self._waiting: queue.Queue = queue.Queue()
        self.cache: dict[str, bytes] = {}  # ready-made short answers
        self._lock = threading.Lock()
        if self.python.exists() and self.script.exists():
            threading.Thread(target=self._start, name="natural-voice", daemon=True).start()

    def rest(self, unused: float) -> None:
        """Stop its process (over a gigabyte of memory) after being silent that long."""
        if self.ready and time.monotonic() - self.used > unused and self._waiting.empty():
            self.resting, self.ready = True, False
            self._proc.kill()
            log.info("The voice is resting; its memory is free")

    def wake(self) -> None:
        """Start it again (a few seconds)."""
        with self._lock:
            if self.resting and not self.closed:
                self.resting = False
                threading.Thread(target=self._start, name="natural-voice", daemon=True).start()

    def _start(self) -> None:
        import struct

        try:
            err = open(config.LOG_FILE.with_suffix(".voice.log"), "a", encoding="utf-8", errors="replace")
            proc = subprocess.Popen([str(self.python), "-I", str(self.script), *self.args], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NO_WINDOW)
        except OSError as exc:
            log.warning("Natural voice could not start: %s", exc)
            return
        self._proc = proc
        if self.closed:  # another voice was picked while this one was starting
            proc.kill()

        def errors() -> None:
            for raw in proc.stderr:
                line = raw.decode("utf-8", "replace")
                if line.startswith("READY"):
                    self.ready = True
                    log.info("Natural voice ready (%s)", self.voice["preset"])
                    threading.Thread(target=self._prewarm, daemon=True).start()
                elif "it/s]" not in line and "Inference..." not in line:
                    err.write(line)
                    err.flush()
            if self._proc is not proc:  # it rested, and a new one took over
                return
            self.ready = False
            if not self.closed and not self.resting:
                log.warning("Natural voice stopped; using the Edge voice")
            while not self._waiting.empty():  # nothing more will come
                self._waiting.get().put(None)

        threading.Thread(target=errors, daemon=True).start()
        while True:
            head = proc.stdout.read(4)
            if len(head) < 4:
                break
            n = struct.unpack("<I", head)[0]
            pcm = proc.stdout.read(n) if n else b""
            out = self._waiting.get()
            out.put(pcm if pcm else None)

    QUICK = ("Yeah?", "Hmm?", "Yes?", "Haan?", "Mm-hm?", "I'm here.")

    def _prewarm(self) -> None:
        """Make the short answers to "Claude?" ahead of time, so they play instantly."""
        voice = self.voice
        for text in self.QUICK:
            if text in self.cache:
                continue
            got = self.speak(text)
            try:
                pcm = got.get(timeout=30) if got else None
            except queue.Empty:
                pcm = None
            if self.voice is not voice:  # changed meanwhile: that change makes its own
                return
            if pcm:
                self.cache[text] = pcm

    def retune(self, voice: dict) -> None:
        """Another Kokoro blend, pitch, size or speed: used from the next sentence on."""
        if voice != self.voice:
            self.voice, self.cache = voice, {}
            if self.ready:
                threading.Thread(target=self._prewarm, daemon=True).start()

    def _request(self, text: str, mood: str) -> dict:
        if not self.kokoro:
            return {"text": text}
        v = self.voice
        rate = int(prosody(text, mood, 0)[0].rstrip("%")) if mood else 0  # moods change the pace, never the pitch
        return {"text": text, "mix": voices.mix(v), "pitch": v["pitch"], "size": v["size"],
                "speed": round(v["speed"] * (1 + rate / 100), 3)}

    def speak(self, text: str, mood: str = "") -> queue.Queue | None:
        """Queue a sentence; returns a queue that gets the PCM (or None if it failed)."""
        if text in self.cache:
            out: queue.Queue = queue.Queue()
            out.put(self.cache[text])
            return out
        self.used = time.monotonic()
        if self.resting:  # asked to speak before it was woken: a few seconds' wait keeps the same voice
            self.wake()
            while not self.ready and time.monotonic() - self.used < 10:
                time.sleep(0.05)
        if not self.ready or self._proc is None or self._proc.poll() is not None:
            return None
        out = queue.Queue()
        if self.kokoro:  # it can't laugh or sigh: it would read the tag out
            text = strip_tags(text)
            if not re.search(r"\w", text):
                out.put(b"\0\0" * 2400)
                return out
        with self._lock:
            try:
                self._waiting.put(out)
                self._proc.stdin.write(json.dumps(self._request(text, mood)).encode("utf-8") + b"\n")
                self._proc.stdin.flush()
            except OSError:
                return None
        return out

    def close(self) -> None:
        self.closed, self.ready = True, False
        if self._proc and self._proc.poll() is None:
            self._proc.kill()


class Speaker:
    """Speaks text, streaming: the voice starts as soon as the first audio arrives.

    on_start(sentence) fires the moment each sentence actually starts playing, so
    subtitles appear exactly with the voice; on_end() fires once when everything is said.
    say_parts() takes sentences one by one (even while Claude is still writing them) and
    synthesizes the next while the current one plays, so there are no gaps.
    """

    RATE = 24000

    def __init__(self, voice: str, on_start=None, on_end=None, rate: str = "+0%", on_begin=None,
                 on_mood=None) -> None:
        self.voice = voice
        self.rate = rate
        try:
            self.base_rate = int(str(rate).strip().rstrip("%"))
        except ValueError:
            self.base_rate = 0
        self.on_mood = on_mood or (lambda mood: None)
        self.on_begin = on_begin or (lambda: None)  # before any audio (mute the mic)
        self.on_start = on_start or (lambda text: None)
        self.on_end = on_end or (lambda: None)
        self._ffmpeg = shutil.which("ffmpeg")
        self._procs: list[subprocess.Popen] = []
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._stream = None
        self._loud: collections.deque = collections.deque(maxlen=400)  # (when, how loud) of the sound being played
        self._loud_end, self._peak = 0.0, 3000.0
        self._online = True
        self._edge_down = 0.0
        self.natural = NaturalVoice(voices.current()) if config.NATURAL_VOICE else None

    def set_voice(self, voice: dict) -> None:
        """Change the English voice now; switching between Kokoro and Chatterbox swaps the process."""
        old = self.natural
        if old is None:
            return
        if old.kokoro and voice["preset"] != voices.CHATTERBOX:
            old.retune(voice)
        elif old.kokoro or voice["preset"] != voices.CHATTERBOX:
            old.close()  # first, so its memory is free for the new one
            self.natural = NaturalVoice(voice)

    def say(self, text: str, mood: str = "") -> None:
        self.say_parts([(text, mood)] if mood else [text])

    def say_parts(self, parts) -> None:
        """Speak an iterable of text pieces in order (it may block while waiting for more)."""
        with self._lock:
            self._stop.clear()
            began = False
            pending: queue.Queue = queue.Queue()

            first = [True]

            def produce() -> None:
                try:
                    mood = ""
                    for part in parts:  # a sentence, or (sentence, mood)
                        if isinstance(part, tuple):
                            part, mood = part[0], part[1] or mood
                        text = _clean(part or "")
                        if not text or self._stop.is_set():
                            continue
                        pieces = [text]
                        if first[0] and not _DEVANAGARI.search(text) and len(text.split()) > 10:
                            # a long opening sentence: say its first clause now, make the rest meanwhile
                            m = re.search(r"^(.{12,}?[,;:—])\s+(.{12,})$", text)
                            if m:
                                pieces = [m.group(1), m.group(2)]
                        first[0] = False
                        for piece in pieces:
                            pending.put((piece, self._synth(piece, mood), mood))
                finally:
                    pending.put(None)

            threading.Thread(target=produce, name="tts-feed", daemon=True).start()
            try:
                while True:
                    item = pending.get()
                    if item is None or self._stop.is_set():
                        break
                    text, chunks, mood = item
                    if not began:
                        began = True
                        self.on_begin()
                    self.on_mood(mood or "neutral")
                    log.info("Juniper: %s", text)
                    print(f"  Juniper: {text}")
                    if not self._play(text, chunks):
                        # The online voice failed (no internet?): keep the same high voice if we can
                        backup = None
                        if self.natural is not None:
                            backup = self.natural.speak(strip_tags(romanize(text)))
                        if backup is not None and self._play(text, self._relay(backup)):
                            continue
                        self.on_start(strip_tags(text))
                        self._sapi(strip_tags(romanize(text)))
            finally:
                self._close_stream()
                if began:
                    self.on_end()

    def stop(self) -> None:
        self._stop.set()
        self._loud_end = 0.0
        for p in list(self._procs) + [self._proc]:
            if p and p.poll() is None:
                p.kill()
        s = self._stream
        if s is not None:
            try:
                s.abort()
            except Exception:
                pass

    # -- streaming edge voice ----------------------------------------------------------------
    def _synth(self, text: str, mood: str = "") -> queue.Queue:
        """Start synthesizing now; PCM chunks arrive on the returned queue, then None.
        An Exception on the queue means the online voice failed."""
        out: queue.Queue = queue.Queue()
        english = not _DEVANAGARI.search(text)
        offline = time.monotonic() < self._edge_down  # the online voice just failed: stay high and fast
        if (english or config.ONE_VOICE or offline) and self.natural is not None:
            # One voice for every language: Hindi/Marathi go to the English voice in Roman spelling
            got = self.natural.speak(text if english else strip_tags(romanize(text)), mood)
            if got is not None:
                def relay() -> None:
                    try:
                        pcm = got.get(timeout=30)
                    except queue.Empty:
                        pcm = None
                    if pcm:
                        for i in range(0, len(pcm), 9600):
                            out.put(pcm[i:i + 9600])
                        out.put(None)
                        return
                    log.warning("Natural voice failed for a sentence; using the Edge voice")
                    edge = self._synth_edge(text, mood)
                    while True:
                        item = edge.get()
                        out.put(item)
                        if item is None:
                            try:  # a failure marker may follow the end marker
                                out.put(edge.get(timeout=20))
                            except queue.Empty:
                                pass
                            return

                threading.Thread(target=relay, daemon=True).start()
                return out
        return self._synth_edge(text, mood)

    def _synth_edge(self, text: str, mood: str = "") -> queue.Queue:
        text = strip_tags(text)
        out: queue.Queue = queue.Queue()
        if not text:
            out.put(None)
            return out
        if not (self._online and self._ffmpeg):
            out.put(RuntimeError("no online voice"))
            out.put(None)
            return out

        def work() -> None:
            import edge_tts

            try:
                proc = subprocess.Popen(
                    [self._ffmpeg, "-loglevel", "quiet", "-probesize", "32", "-analyzeduration", "0",
                     "-fflags", "nobuffer", "-f", "mp3", "-i", "pipe:0",
                     "-f", "s16le", "-ac", "1", "-ar", str(self.RATE), "pipe:1"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, creationflags=_NO_WINDOW)
            except OSError as exc:
                out.put(exc)
                out.put(None)
                return
            self._procs.append(proc)

            def read() -> None:
                while True:
                    b = proc.stdout.read1(4800)
                    if not b:
                        break
                    out.put(b)
                out.put(None)

            reader = threading.Thread(target=read, daemon=True)
            reader.start()

            async def go() -> int:
                n = 0
                rate, pitch, volume = prosody(text, mood, self.base_rate)
                pitch = f"{int(pitch[:-2]) + config.VOICE_PITCH_HZ:+d}Hz"
                voice = voice_for(text, self.voice)
                async for c in edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, volume=volume).stream():
                    if c["type"] == "audio" and c["data"]:
                        proc.stdin.write(c["data"])
                        proc.stdin.flush()
                        n += 1
                return n

            failed = None
            try:
                if not asyncio.run(asyncio.wait_for(go(), 15)):
                    failed = RuntimeError("no audio")
            except Exception as exc:  # offline, or the service changed
                failed = exc
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            if failed is not None:
                log.warning("Online voice failed (%s); using a backup voice", failed)
                self._edge_down = time.monotonic() + 60  # skip it for a minute: no internet?
                proc.kill()
                reader.join(2)
                out.put(failed)  # after the reader's None: _play checks for it
            proc.wait()
            if proc in self._procs:
                self._procs.remove(proc)

        threading.Thread(target=work, name="tts-synth", daemon=True).start()
        return out

    def _play(self, text: str, chunks: queue.Queue) -> bool:
        """Play one sentence's PCM; False if no audio came (caller falls back)."""
        import sounddevice as sd

        started = False
        while not self._stop.is_set():
            try:
                b = chunks.get(timeout=15)
            except queue.Empty:
                break
            if b is None:
                # a failure is posted right after the end marker
                try:
                    if isinstance(chunks.get(timeout=0.05), Exception) and not started:
                        return False
                except queue.Empty:
                    pass
                break
            if isinstance(b, Exception):
                if not started:
                    return False
                break
            if self._stream is None:
                self._stream = sd.RawOutputStream(samplerate=self.RATE, channels=1, dtype="int16", latency="low")
                self._stream.start()
            if not started:
                started = True
                self.on_start(strip_tags(text))  # subtitle appears with the first sound
            self._measure(b)
            self._stream.write(b)
        return started or self._stop.is_set()

    def _measure(self, pcm: bytes) -> None:
        """Note how loud each 40 ms of this sound is and when it will be heard, for the mouth."""
        sound = np.frombuffer(pcm[:len(pcm) // 2 * 2], np.int16).astype(np.float32)
        at = max(time.monotonic() + float(self._stream.latency or 0), self._loud_end)
        step = self.RATE // 25
        for i in range(0, len(sound), step):
            level = float(np.sqrt(np.mean(sound[i:i + step] ** 2)))
            self._peak = max(level, self._peak * 0.998, 800.0)
            self._loud.append((at + i / self.RATE, level / self._peak))
        self._loud_end = at + len(sound) / self.RATE

    def loudness(self) -> float | None:
        """How loud its voice is right now, 0 to 1; None when that isn't known (another voice, or silence)."""
        now = time.monotonic()
        if now > self._loud_end + 0.1:
            return None
        return next((level for at, level in reversed(list(self._loud)) if at <= now), 0.0)

    def _close_stream(self) -> None:
        s, self._stream = self._stream, None
        if s is not None:
            try:
                if self._stop.is_set():
                    s.abort()
                else:
                    s.stop()  # plays what's left in the buffer
                s.close()
            except Exception:
                pass

    @staticmethod
    def _relay(got: queue.Queue) -> queue.Queue:
        """The natural voice's whole-sentence PCM as playable chunks (an Exception if it failed)."""
        out: queue.Queue = queue.Queue()

        def run() -> None:
            try:
                pcm = got.get(timeout=30)
            except queue.Empty:
                pcm = None
            if pcm:
                for i in range(0, len(pcm), 9600):
                    out.put(pcm[i:i + 9600])
            else:
                out.put(RuntimeError("natural voice failed"))
            out.put(None)

        threading.Thread(target=run, daemon=True).start()
        return out

    def _sapi(self, text: str) -> None:
        # Text goes in on stdin, never into the command line.
        # Last resort: the built-in Windows voice, but a female one with the pitch raised, to stay close
        # to the usual voice (SSML; the text is escaped so it can't change the markup).
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "try { $s.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::Female) } catch {}; "
            "$t = [System.Security.SecurityElement]::Escape([Console]::In.ReadToEnd()); "
            "$s.SpeakSsml('<speak version=\"1.0\" xmlns=\"http://www.w3.org/2001/10/synthesis\" xml:lang=\"en-US\">"
            "<prosody pitch=\"high\" rate=\"medium\">' + $t + '</prosody></speak>')"
        )
        self._proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            stdin=subprocess.PIPE,
            text=True,
            creationflags=_NO_WINDOW,
        )
        self._proc.communicate(text)


_SAY_KEY = re.compile(r'"say"\s*:\s*"')
_MOOD_KEY = re.compile(r'"mood"\s*:\s*"([a-z]+)"')
_ESC = {"n": " ", "t": " ", "r": "", '"': '"', "\\": "\\", "/": "/", "b": "", "f": ""}
_SENTENCE_END = re.compile(r"[.!?…।]+[\"')\]]*\s+")


def partial_say(raw: str) -> tuple[str, bool] | None:
    """The "say" value of a JSON reply that may still be arriving: (text so far, complete?)."""
    m = _SAY_KEY.search(raw)
    if not m:
        return None
    out, i, n = [], m.end(), len(raw)
    while i < n:
        c = raw[i]
        if c == "\\":
            if i + 1 >= n:
                break
            e = raw[i + 1]
            if e == "u":
                if i + 6 > n:
                    break
                try:
                    out.append(chr(int(raw[i + 2 : i + 6], 16)))
                except ValueError:
                    pass
                i += 6
                continue
            out.append(_ESC.get(e, e))
            i += 2
            continue
        if c == '"':
            return "".join(out), True
        out.append(c)
        i += 1
    return "".join(out), False


class SayStream:
    """Turns Claude's reply, while it is still being written, into whole sentences to speak.

    feed(raw_so_far) from the brain's partial output; finish(final_say) when the reply is
    complete. Iterate over it (in the speaking thread) to get sentences as they're ready."""

    def __init__(self) -> None:
        self._q: queue.Queue = queue.Queue()
        self._sent = 0  # characters of "say" already handed out
        self._done = False
        self._lock = threading.Lock()
        self.mood = ""

    def feed(self, raw: str) -> None:
        if not self.mood and (m := _MOOD_KEY.search(raw)):
            self.mood = m.group(1)
        got = partial_say(raw)
        if not got:
            return
        text, complete = got
        with self._lock:
            if self._done:
                return
            rest = text[self._sent :]
            cut = 0
            for m in _SENTENCE_END.finditer(rest):
                if len(rest[: m.end()].split()) >= 2 or cut:
                    cut = m.end()
            if complete:
                cut = len(rest)
            if cut:
                piece = rest[:cut].strip()
                self._sent += cut
                if piece:
                    self._q.put((piece, self.mood))

    def finish(self, final_say: str) -> None:
        with self._lock:
            if self._done:
                return
            self._done = True
            if self._sent == 0:
                rest = final_say
            else:
                # whatever wasn't spoken yet (if the final text still matches what we streamed)
                got = final_say[self._sent :] if len(final_say) >= self._sent else ""
                rest = got
            if rest.strip():
                self._q.put((rest.strip(), self.mood))
            self._q.put(None)

    def spoken(self) -> bool:
        return self._sent > 0

    def __iter__(self):
        while True:
            item = self._q.get()
            if item is None:
                return
            yield item


def synthesize(text: str, voice: str, rate: str = "+0%") -> bytes:
    """MP3 bytes of text in the Edge neural voice (for the phone app)."""
    import edge_tts

    async def go() -> bytes:
        chunks = []
        async for chunk in edge_tts.Communicate(_clean(text), voice, rate=rate).stream():
            if chunk["type"] == "audio":
                chunks.append(chunk["data"])
        return b"".join(chunks)

    return asyncio.run(asyncio.wait_for(go(), 20))
