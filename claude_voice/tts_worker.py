"""Natural English voice: Chatterbox Turbo on the GPU, in its own Python (.tts-venv).

Run by speech.Speaker as a child process. Protocol:
  stdin:  one JSON object per line: {"text": "..."}
  stdout: for each request, a 4-byte little-endian length, then that many bytes of
          24 kHz mono 16-bit PCM. Length 0 means it failed;
          readiness is the line "READY <rate>" on stderr.
Uses the model's built-in voice: no voice cloning. Output carries Resemble's PerTh watermark.
"""

import json
import os
import struct
import sys

# Libraries print progress to stdout; keep the real stdout for audio only.
_out = os.fdopen(os.dup(1), "wb", buffering=0)
os.dup2(2, 1)
sys.stdout = sys.stderr

import numpy as np  # noqa: E402
import torch  # noqa: E402
from chatterbox.tts_turbo import ChatterboxTurboTTS  # noqa: E402


def send(pcm: bytes) -> None:
    _out.write(struct.pack("<I", len(pcm)) + pcm)


def main() -> None:
    model = ChatterboxTurboTTS.from_pretrained(device="cuda" if torch.cuda.is_available() else "cpu")
    steps = float(sys.argv[1]) if len(sys.argv) > 1 else 0.0  # raise the pitch (cuter), same speed
    formant = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0  # >1 = smaller, younger-sounding voice
    sr = model.sr
    import pyloudnorm as pyln
    import pyworld as pw
    from scipy.signal import butter, sosfilt

    presence = butter(2, [2500, 6000], btype="band", fs=sr, output="sos")
    lowcut = butter(2, 90, btype="high", fs=sr, output="sos")
    meter = pyln.Meter(sr)

    def shift(wav):
        """Raise the pitch with the WORLD vocoder: it re-sings the same voice at a new pitch,
        without the metallic smear of stretching and resampling."""
        if not steps and formant == 1.0:
            return wav
        y = wav.astype(np.float64)
        f0, t = pw.harvest(y, sr, f0_floor=70, f0_ceil=800, frame_period=5.0)
        sp, ap = pw.cheaptrick(y, f0, t, sr), pw.d4c(y, f0, t, sr)
        if formant != 1.0:
            n = sp.shape[1]
            src = np.clip(np.arange(n) / formant, 0, n - 1)
            sp = np.stack([np.interp(src, np.arange(n), r) for r in sp])
            ap = np.stack([np.interp(src, np.arange(n), r) for r in ap])
        return pw.synthesize(f0 * 2 ** (steps / 12), sp, ap, sr, frame_period=5.0)

    def clear(y):
        """A little lift where speech clarity lives (2.5-6 kHz), no rumble, steady loudness."""
        y = sosfilt(lowcut, y + 0.35 * sosfilt(presence, y))
        if len(y) > sr * 0.5:  # loudness needs at least ~0.4 s of audio
            y = pyln.normalize.loudness(y, meter.integrated_loudness(y), -16.0)
        return y

    clear(shift(model.generate("Ready.").squeeze().float().cpu().numpy()))  # warm up
    print("READY", model.sr, flush=True)
    for line in sys.stdin:
        try:
            text = json.loads(line).get("text", "").strip()
            if not text:
                send(b"")
                continue
            with torch.inference_mode():
                wav = model.generate(text).squeeze().float().cpu().numpy()
            wav = clear(shift(wav))
            peak = float(np.abs(wav).max() or 1.0)
            wav = wav * (0.95 / peak) if peak > 0.95 else wav
            send((np.clip(wav, -1, 1) * 32767).astype("<i2").tobytes())
        except Exception as exc:  # one bad sentence must not kill the voice
            print("TTS error:", exc, flush=True)
            send(b"")


if __name__ == "__main__":
    main()
