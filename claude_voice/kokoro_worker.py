"""Blended English voice: Kokoro on the CPU, in its own Python (.kokoro-venv).

Run by speech.NaturalVoice as a child process. Protocol (same audio side as tts_worker.py):
  stdin:  one JSON object per line: {"text", "mix": {"af_heart": 0.5, ...}, "pitch", "size", "speed"}
  stdout: for each request, a 4-byte little-endian length, then that many bytes of
          24 kHz mono 16-bit PCM. Length 0 means it failed;
          readiness is the line "READY <rate>" on stderr.
Only Kokoro's own synthetic voices and mixes of them: no voice cloning.
"""

import json
import os
import struct
import sys
import warnings

# Libraries print progress to stdout; keep the real stdout for audio only.
_out = os.fdopen(os.dup(1), "wb", buffering=0)
os.dup2(2, 1)
sys.stdout = sys.stderr

import numpy as np  # noqa: E402
import onnxruntime as ort  # noqa: E402
import pyloudnorm as pyln  # noqa: E402
import pyworld as pw  # noqa: E402
from kokoro_onnx import Kokoro  # noqa: E402
from scipy.signal import butter, sosfilt  # noqa: E402

SR = 24000
warnings.filterwarnings("ignore", message="Possible clipped samples")  # make() limits the peak itself


def send(pcm: bytes) -> None:
    _out.write(struct.pack("<I", len(pcm)))
    view = memoryview(pcm)
    while view:  # an unbuffered pipe may take only part of a long sentence
        view = view[_out.write(view):]


def reshape(wav, steps: float, size: float):
    """Change the pitch (semitones) and the size of the voice (>1 = smaller, cuter) at the same speed."""
    if not steps and size == 1.0:
        return wav
    y = np.ascontiguousarray(wav, dtype=np.float64)
    f0, t = pw.dio(y, SR, f0_floor=70, f0_ceil=600, frame_period=5.0)
    f0 = pw.stonemask(y, f0, t, SR)
    sp, ap = pw.cheaptrick(y, f0, t, SR), pw.d4c(y, f0, t, SR)
    if size != 1.0:
        n = sp.shape[1]
        src = np.clip(np.arange(n) / size, 0, n - 1)
        lo = np.floor(src).astype(int)
        hi, frac = np.minimum(lo + 1, n - 1), src - lo
        sp = np.ascontiguousarray(sp[:, lo] * (1 - frac) + sp[:, hi] * frac)
        ap = np.ascontiguousarray(ap[:, lo] * (1 - frac) + ap[:, hi] * frac)
    return pw.synthesize(f0 * 2 ** (steps / 12), sp, ap, SR, frame_period=5.0)


def main() -> None:
    folder = sys.argv[1]
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    session = ort.InferenceSession(os.path.join(folder, "kokoro-v1.0.onnx"), opts,
                                   providers=["CPUExecutionProvider"])
    kokoro = Kokoro.from_session(session, os.path.join(folder, "voices-v1.0.bin"))
    lowcut = butter(2, 90, btype="high", fs=SR, output="sos")
    meter = pyln.Meter(SR)
    styles: dict[str, np.ndarray] = {}

    def blend(mix: dict) -> np.ndarray:
        key = json.dumps(mix, sort_keys=True)
        if key not in styles:
            total = sum(mix.values())
            styles[key] = sum(kokoro.get_voice_style(n) * (w / total) for n, w in mix.items()).astype(np.float32)
        return styles[key]

    def make(req: dict) -> bytes:
        mix = {n: float(w) for n, w in (req.get("mix") or {"af_heart": 1}).items() if float(w) > 0}
        lang = "en-gb" if max(mix, key=mix.get).startswith("b") else "en-us"
        speed = min(2.0, max(0.5, float(req.get("speed", 1))))
        wav, _ = kokoro.create(req["text"], voice=blend(mix), speed=speed, lang=lang)
        wav = sosfilt(lowcut, reshape(wav, float(req.get("pitch", 0)), float(req.get("size", 1))))
        if len(wav) > SR * 0.5:  # steady loudness; it needs at least ~0.4 s of audio
            wav = pyln.normalize.loudness(wav, meter.integrated_loudness(wav), -16.0)
        peak = float(np.abs(wav).max() or 1.0)
        wav = wav * (0.95 / peak) if peak > 0.95 else wav
        return (np.clip(wav, -1, 1) * 32767).astype("<i2").tobytes()

    make({"text": "Ready."})  # warm up
    print("READY", SR, flush=True)
    for line in sys.stdin.buffer:
        try:
            send(make(json.loads(line)))
        except Exception as exc:  # one bad sentence must not kill the voice
            print("TTS error:", exc, flush=True)
            send(b"")


if __name__ == "__main__":
    main()
