"""Settings. Override any of them with an environment variable CLAUDE_VOICE_<NAME>."""

from __future__ import annotations

import os
from pathlib import Path

from . import perf

ROOT = Path(__file__).resolve().parents[1]


def _env(name: str, default: str) -> str:
    return os.environ.get(f"CLAUDE_VOICE_{name}", default).strip()


SETTINGS_FILE = ROOT / "settings.json"


def setting(name: str, default=None):
    import json

    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8")).get(name, default)
    except (OSError, ValueError):
        return default


def save_setting(name: str, value) -> None:
    import json

    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data[name] = value
    SETTINGS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


# Full, light, or auto = light on PCs that are short of memory or processor cores (see perf.py).
# Light: smaller speech model, online voice, no listening to what the PC plays, 30 fps mascot.
# Changed from the mascot's menu; anything set below by hand still wins.
PERFORMANCE = (_env("PERFORMANCE", "") or str(setting("performance", "auto"))).lower()
LIGHT = PERFORMANCE == "light" or PERFORMANCE != "full" and perf.weak()


# Claude Code model alias: opus, sonnet or haiku. Haiku uses the least of your plan's limits;
# most everyday commands never reach Claude at all (see local_commands.py).
MODEL = _env("MODEL", "claude-opus-5-5")
EFFORT = _env("EFFORT", "low")  # low = quickest replies; medium, high think longer; empty = the model's default
# Start a fresh Claude conversation after this many idle seconds (old context costs tokens).
CONTEXT_IDLE_RESET = float(_env("CONTEXT_RESET", "600"))
# Messaging: WhatsApp contacts saved by voice ("Claude, save Mom's number as ...").
CONTACTS_FILE = ROOT / "contacts.json"
COUNTRY_CODE = _env("COUNTRY_CODE", "91")  # added to 10-digit numbers
# Screen awareness: local log of which windows you used (never uploaded).
ACTIVITY_LOG = ROOT / "activity.jsonl"
LOG_ACTIVITY = _env("LOG_ACTIVITY", "1") == "1"
# faster-whisper model: tiny.en, base.en, small.en (bigger = more accurate, slower).
# "auto" = multilingual (English, Hindi, Marathi): large-v3-turbo on the GPU, small on the CPU, or base in light mode.
WHISPER_MODEL = _env("WHISPER", "auto")  # fast first pass: hears everything, spots "Claude"
WHISPER_ACCURATE = _env("WHISPER_ACCURATE", "small.en")  # second pass for unclear or exact-word requests
REFINE = _env("REFINE", "auto")  # auto, always or never
# Edge neural voice (online). Falls back to the offline Windows voice.
VOICE = _env("VOICE", "en-US-AriaNeural")  # English fallback when the natural voice is off
VOICE_RATE = _env("VOICE_RATE", "+6%")  # a touch brisker
VOICE_HI = _env("VOICE_HI", "hi-IN-SwaraNeural")  # replies in Hindi
VOICE_MR = _env("VOICE_MR", "mr-IN-AarohiNeural")  # replies in Marathi
NATURAL_VOICE = _env("NATURAL_VOICE", "0" if LIGHT else "1") != "0"  # offline English voice: Kokoro blends (CPU) or Chatterbox (GPU)
KOKORO_DIR = ROOT / "models" / "kokoro"
KOKORO_PYTHON = ROOT / ".kokoro-venv" / "Scripts" / "python.exe"
CHATTERBOX_PYTHON = ROOT / ".tts-venv" / "Scripts" / "python.exe"
ONE_VOICE = _env("ONE_VOICE", "0") == "1"  # Hindi/Marathi in the same natural voice (Roman spelling)
# One cute, high voice in every language (about 300 Hz): the female voices raised a little
VOICE_SEMITONES = float(_env("VOICE_SEMITONES", "3"))  # natural English voice
VOICE_FORMANT = float(_env("VOICE_FORMANT", "1.0"))  # 1.05 = a smaller, cuter-sounding voice
VOICE_PITCH_HZ = int(_env("VOICE_PITCH_HZ", "65"))  # Edge voices (Hindi, Marathi, fallback)
MEMORY_FILE = ROOT / "memory.json"
MASCOT_SIZE = float(_env("MASCOT_SIZE", "1"))  # 1 = the original size
FPS = 30 if _env("FPS", "30" if LIGHT else "60") == "30" else 60  # the mascot's animation
MASCOT_STYLE = _env("MASCOT_STYLE", "pixel").lower()  # pixel = the Claude critter; sticker = the pup art in assets/mascot
PIXEL_BITS = _env("PIXEL_BITS", "32")  # 32 = finer shaded pixels; 64 = smooth lit 3D-toy look; 8 = flat original
# Microphone: device index or part of its name; empty = Windows default.
MIC_DEVICE = _env("MIC", "")
# Lowest volume counted as speech (raise it in a noisy room, lower it for a quiet mic).
MIC_MIN_LEVEL = float(_env("MIC_LEVEL", "0.006"))
# Hand gestures.
GESTURES_ON_START = _env("GESTURES", "0") == "1"  # off until you say "Claude, gestures on"
CAMERA_INDEX = int(_env("CAMERA", "0"))
CAMERA_VIEW = _env("CAMERA_VIEW", "1") != "0"  # webcam picture in the bottom-left corner while gestures are on
HAND_MODEL = ROOT / "models" / "hand_landmarker.task"
# After a reply, keep listening this long without needing "Claude" again.
FOLLOW_UP_SECONDS = float(_env("FOLLOW_UP", "20"))  # keep listening this long after a reply
# Wait this long for a spoken "yes" before cancelling a risky action.
CONFIRM_SECONDS = 8.0

# Seeing: attach a screenshot to every request that reaches Claude (local commands never do).
SEE_ALWAYS = _env("SEE_ALWAYS", "1") == "1"
SHOT_WIDTH = int(_env("SHOT_WIDTH", "1280" if LIGHT else "1600"))  # wider = sharper for Claude, more tokens
# Commenting on what you're doing, unasked: off, sometimes (every ~4 min at most) or often (~1.5 min).
# Changed from the mascot's menu or by voice ("Claude, stop commenting"); saved in settings.json.
COMMENTARY_DEFAULT = _env("COMMENTARY", "often")
COMMENTARY_GAP = {"sometimes": 180.0, "often": 45.0}
# Hear what the PC plays (videos, clips, songs) from the sound output itself, transcribed locally.
HEAR_PLAYBACK = _env("HEAR_PLAYBACK", "0" if LIGHT else "1") == "1"


LOG_FILE = ROOT / "claude_voice.log"
PROMPT_FILE = ROOT / "claude_voice" / "system_prompt.md"

# Phone app (iOS/Android web app served from this PC; see remote.py)
REMOTE = _env("REMOTE", "1") == "1"
REMOTE_PORT = int(_env("REMOTE_PORT", "8765"))
