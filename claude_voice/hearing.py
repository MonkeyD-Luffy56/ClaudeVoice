"""Hears what the PC is playing (videos, clips, songs) straight from the sound output, not the mic.

The audio is turned into text on this PC, in short pieces, with the speech model the mic already
uses, and only the last minute or so of text is kept, in memory. Nothing is recorded to disk.
It listens to any sound the PC plays (except while a call, meeting or private window is in front),
cuts it at natural pauses so lines arrive a few seconds after they're said, and drops the audio while the assistant
itself is talking, so it never hears its own voice.
"""

from __future__ import annotations

import collections
import logging
import threading
import time
import warnings

import numpy as np

log = logging.getLogger(__name__)

RATE = 16000
_MIN = 2.0  # a piece is sent at the first pause after this many seconds...
_MAX = 6.0  # ...or at this length if nobody pauses
_BLOCK = RATE // 4  # 250 ms
_KEEP = 75.0  # seconds of dialogue to remember


class PlaybackHearing:
    def __init__(self, stt, allowed, assistant_talking) -> None:
        self.stt = stt
        self.allowed = allowed  # () -> bool: False during calls, meetings and private windows
        self.assistant_talking = assistant_talking  # () -> bool
        self._lines: collections.deque[tuple[float, str]] = collections.deque()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._playing = False
        self.last_heard = 0.0  # when new dialogue last arrived

    def start(self) -> None:
        threading.Thread(target=self._check_playing, name="hearing-status", daemon=True).start()
        threading.Thread(target=self._run, name="hearing", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def recent(self, seconds: float = 45.0) -> str:
        """Dialogue heard from the PC's sound in the last `seconds`, oldest first."""
        cut = time.monotonic() - seconds
        with self._lock:
            return " ".join(t for at, t in self._lines if at >= cut)

    # ------------------------------------------------------------------
    def _check_playing(self) -> None:
        while not self._stop.wait(2):
            try:
                self._playing = bool(self.allowed())
            except Exception:
                self._playing = False

    def _run(self) -> None:
        try:
            import soundcard as sc
        except ImportError:
            log.warning("soundcard isn't installed; can't hear what the PC plays")
            return
        warnings.filterwarnings("ignore", module="soundcard")  # "data discontinuity" notices
        while not self._stop.is_set():
            try:
                speaker = sc.default_speaker()
                device = sc.get_microphone(id=str(speaker.name), include_loopback=True)
                log.info("Hearing what plays on %s", speaker.name)
                self._listen(sc, device, speaker.name)
            except Exception:
                log.exception("Hearing the PC's sound failed; retrying")
                self._stop.wait(10)

    def _listen(self, sc, device, name: str) -> None:
        buf: list[np.ndarray] = []
        levels: list[float] = []
        checked = time.monotonic()
        with device.recorder(samplerate=RATE, channels=1, blocksize=RATE // 2) as rec:
            # while it waits for sound, soundcard asks the driver for its timing over a thousand times a second;
            # 20 looks a second are plenty with half a second of buffer (silence counts as silence after 0.2 s)
            rec.__class__ = type("_Calm", (type(rec),), {"deviceperiod": (0.05, 0.2)})
            while not self._stop.is_set():
                block = rec.record(numframes=_BLOCK)[:, 0].astype(np.float32)
                if time.monotonic() - checked > 15:  # headphones plugged in or out: follow the default output
                    checked = time.monotonic()
                    if sc.default_speaker().name != name:
                        return
                if not self._playing or self.assistant_talking():
                    buf, levels = [], []
                    continue
                level = float(np.sqrt(np.mean(block * block)))
                if not buf and level < 0.003:
                    continue  # silence between lines
                buf.append(block)
                levels.append(level)
                secs = len(buf) * _BLOCK / RATE
                paused = secs >= _MIN and level < 0.35 * float(np.median(levels))
                if paused or secs >= _MAX:
                    audio = np.concatenate(buf)
                    buf, levels = [], []
                    threading.Thread(target=self._hear, args=(audio,), daemon=True).start()

    def _hear(self, audio: np.ndarray) -> None:
        if float(np.sqrt(np.mean(audio * audio))) < 0.003:
            return  # silence
        text = self.stt.media(audio)
        if not text:
            return
        now = time.monotonic()
        with self._lock:
            self._lines.append((now, text))
            while self._lines and self._lines[0][0] < now - _KEEP:
                self._lines.popleft()
        self.last_heard = now
        log.debug("Heard from the PC: %s", text)
