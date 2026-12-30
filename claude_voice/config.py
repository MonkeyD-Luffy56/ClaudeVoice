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
# chosen in JuniperAI's settings (settings.json); an environment variable still wins
MODEL = _env("MODEL", "") or str(setting("model", "") or "claude-opus-5-5")
EFFORT = _env("EFFORT", "") if "CLAUDE_VOICE_EFFORT" in os.environ else str(setting("effort", "low"))
MODELS = {"claude-opus-5-5": "Opus 5.5", "claude-sonnet-5-5": "Sonnet 5.5", "claude-haiku-5-5": "Haiku 5.5",
          "claude-fable-5-2": "Fable 5.2"}
EFFORTS = ("low", "medium", "high", "")  # "" = the model's own default
# Start a fresh Claude conversation after this many idle seconds (old context costs tokens).
CONTEXT_IDLE_RESET = float(_env("CONTEXT_RESET", "3000"))  # seconds; Claude keeps a conversation cached for an hour, so a new one costs more before that
# Messaging: WhatsApp contacts saved by voice ("Claude, save Mom's number as ...").
CONTACTS_FILE = ROOT / "contacts.json"
USAGE_FILE = ROOT / "usage.json"  # tokens per day (usage.py)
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
MEMORY_FILE = ROOT / "memory.db"
OLD_MEMORY_FILE = ROOT / "memory.json"  # moved into memory.db the first time
IDENTITY_FILE = ROOT / "identity.json"  # who the companion is (identity.py)
EXPRESSIONS_FILE = ROOT / "expressions.json"  # animations it made itself (expressions.py)
WORKSHOP = ROOT / "workshop"  # its notebook: research notes and small creative pieces
# Its own time (studio.py). Each session uses some of your Claude plan; 0 turns that kind off.
REFLECT_AFTER = int(_env("REFLECT_AFTER", "8"))  # things you said since the last reflection
REFLECT_PER_DAY = int(_env("REFLECT_PER_DAY", "2"))
OWN_SESSIONS = int(_env("OWN_SESSIONS", "4"))  # a day, together: exploring, its own projects, improving the app; also in the menu
REST_AFTER = float(_env("REST_AFTER", "600"))  # idle seconds before the speech model and the voice give their memory back
STARTS_PER_DAY = int(_env("STARTS_PER_DAY", "4"))  # conversations it may start by itself
QUIET_HOURS = None  # no quiet hours unless you set some, from the menu or by voice
NIGHT = [23, 8]  # what the menu's quiet-hours switch sets
CHANGES_FILE = ROOT / "CHANGES.md"  # what changed in the app, newest first
PLANS_FILE = ROOT / "plans.json"  # tasks, reminders and projects (planner.py)
ROOM_FILE = ROOT / "room.json"  # its furniture (room.py)
CURIOSITY_FILE = ROOT / "curiosity.json"  # its questions and what it found out (curiosity.py)
CHAT_FILE = ROOT / "chat.json"
OUTCOMES_FILE = ROOT / "outcomes.json"  # how its talk has landed: counts only (outcomes.py)  # the written chat's history (chat.py)
TOGETHER_FILE = ROOT / "together.json"  # recurring topics and running jokes with you (together.py)
HEART_FILE = ROOT / "heart.json"  # what it feels and is fond of (heart.py)
VENTURES_FILE = ROOT / "ventures.json"  # its own projects and what it decided (ventures.py)
PROPOSAL_FILE = ROOT / "proposal.json"  # a change to the app it made, waiting for you (selfwork.py)
SESSION_FILE = ROOT / "session.json"  # how the last session ended (keep.py)
BACKUPS = ROOT / "backups"  # daily copies of its memory and character (keep.py)
RESEARCH_PER_DAY = int(_env("RESEARCH_PER_DAY", "6"))  # web research you ask for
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
COMMENTARY_GAP = {"sometimes": 180.0, "often": 60.0}
GLANCES_PER_HOUR = int(_env("GLANCES_PER_HOUR", "20"))  # each one sends the screen to Claude
GLANCE_WIDTH = 1152  # a smaller picture than for your questions: the text on the screen goes along anyway
# Hear what the PC plays (videos, clips, songs) from the sound output itself, transcribed locally.
HEAR_PLAYBACK = _env("HEAR_PLAYBACK", "0" if LIGHT else "1") == "1"


LOG_FILE = ROOT / "claude_voice.log"
PROMPT_FILE = ROOT / "claude_voice" / "system_prompt.md"

# Phone app (iOS/Android web app served from this PC; see remote.py)
REMOTE = _env("REMOTE", "1") == "1"
REMOTE_PORT = int(_env("REMOTE_PORT", "8765"))

# The desk mascot (Arduino UNO R4 WiFi with two round eye screens) by USB; see deskbuddy.py
DESK_MASCOT = _env("DESK_MASCOT", "1") == "1"
DESK_MASCOT_HOST = _env("DESK_MASCOT_HOST", "")  # its Wi-Fi address(es), comma separated, if it is not on your hotspot
DESK_BROWSER_DIR = ROOT / "desk-browser"  # the desk mascot's small browser: its own profile, none of yours
DESK_TABS = _env("DESK_TABS", "1") != "0"  # links she opens go to its left screen while it's linked
