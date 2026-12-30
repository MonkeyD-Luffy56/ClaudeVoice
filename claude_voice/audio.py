"""Always-on microphone: splits the stream into utterances with an adaptive energy gate."""

from __future__ import annotations

import collections
import logging
import queue
import threading

import numpy as np
import sounddevice as sd

log = logging.getLogger(__name__)

RATE = 16000
FRAME = 480  # 30 ms
_START_FRAMES = 3  # ~90 ms above the gate starts an utterance
_END_FRAMES = 20  # ~600 ms of quiet ends it (snappier replies)
_MAX_FRAMES = int(15 * RATE / FRAME)  # 15 s cap
_PREROLL = 10  # keep ~300 ms before the start so the first word isn't clipped
_MIN_SAMPLES = int(0.35 * RATE)


def _pick_device(spec: str):
    if not spec:
        return None
    if spec.isdigit():
        return int(spec)
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and spec.lower() in d["name"].lower():
            return i
    log.warning("No microphone matching %r; using the default", spec)
    return None


class Listener:
    def __init__(self, device: str = "", min_level: float = 0.006) -> None:
        self.device = _pick_device(device)
        self.min_level = min_level
        self.utterances: queue.Queue[np.ndarray] = queue.Queue()
        self._frames: queue.Queue[np.ndarray] = queue.Queue()
        self._muted = threading.Event()
        self._reset = threading.Event()
        self._noise = min_level / 2
        self._stream = None
        self.you: float | None = None  # how loud you are, 0-1, while you're talking (None otherwise): for the desk mascot

    @property
    def device_name(self) -> str:
        info = sd.query_devices(self.device, kind="input")
        return info["name"]

    def start(self) -> None:
        self._stream = sd.InputStream(
            samplerate=RATE,
            channels=1,
            dtype="float32",
            blocksize=FRAME,
            device=self.device,
            callback=self._callback,
        )
        self._stream.start()
        threading.Thread(target=self._segment, name="mic", daemon=True).start()

    def mute(self) -> None:
        """Stop hearing (while the assistant itself is talking)."""
        self._muted.set()
        self.you = None

    def unmute(self) -> None:
        self._drain(self._frames)
        self._reset.set()
        self._muted.clear()

    def clear(self) -> None:
        """Forget utterances that were captured but not handled yet."""
        self._drain(self.utterances)

    @staticmethod
    def _drain(q: queue.Queue) -> None:
        try:
            while True:
                q.get_nowait()
        except queue.Empty:
            pass

    def _callback(self, indata, frames, time_info, status) -> None:
        if not self._muted.is_set():
            self._frames.put(indata[:, 0].copy())

    def _segment(self) -> None:
        pre: collections.deque[np.ndarray] = collections.deque(maxlen=_PREROLL)
        buf: list[np.ndarray] = []
        speaking, loud, quiet = False, 0, 0
        while True:
            frame = self._frames.get()
            if self._reset.is_set():
                self._reset.clear()
                pre.clear()
                buf, speaking, loud, quiet = [], False, 0, 0
            rms = float(np.sqrt(np.mean(frame * frame)))
            gate = max(self._noise * 3.0, self.min_level)
            if not speaking:
                pre.append(frame)
                if rms > gate:
                    loud += 1
                else:
                    loud = 0
                    self._noise = 0.97 * self._noise + 0.03 * rms
                if loud >= _START_FRAMES:
                    speaking, buf, quiet = True, list(pre), 0
                continue
            buf.append(frame)
            self.you = min(1.0, rms / (gate * 8))
            quiet = quiet + 1 if rms < gate * 0.7 else 0
            if quiet >= _END_FRAMES or len(buf) >= _MAX_FRAMES:
                audio = np.concatenate(buf)
                speaking, loud, buf = False, 0, []
                self.you = None
                pre.clear()
                if len(audio) >= _MIN_SAMPLES:
                    self.utterances.put(audio)
