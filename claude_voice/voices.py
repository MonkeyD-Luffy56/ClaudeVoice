"""The mascot's voices: ready-made Kokoro blends, plus the settings made in the Voice window."""

from . import config

CHATTERBOX = "Chatterbox (graphics card)"
# name: (blend of Kokoro's synthetic voices, pitch in semitones, voice size (>1 = smaller), speed)
PRESETS = {
    "Sprout (small and cute)": ({"af_heart": .5, "af_sky": .25, "jf_alpha": .25}, 5.0, 1.06, 1.0),
    "Spark (bright)": ({"af_heart": .5, "af_bella": .3, "af_nova": .2}, 3.0, 1.0, 1.05),
    "Sage (dry British)": ({"bf_emma": .6, "af_nicole": .2, "af_heart": .2}, 1.0, 1.0, 1.0),
    "Hush (soft)": ({"af_nicole": .5, "af_heart": .5}, 2.0, 1.0, 1.1),
    "Ember (deep)": ({"am_michael": .5, "am_fenrir": .3, "bm_george": .2}, 0.0, 1.0, 1.0),
}
DEFAULT = next(iter(PRESETS))
# single voices that can be stirred into a preset
EXTRAS = ("af_alloy af_aoede af_bella af_heart af_jessica af_kore af_nicole af_nova af_river af_sarah af_sky "
          "am_adam am_echo am_eric am_fenrir am_liam am_michael am_onyx am_puck "
          "bf_alice bf_emma bf_isabella bf_lily bm_daniel bm_fable bm_george bm_lewis jf_alpha").split()
_KINDS = {"af": "US female", "am": "US male", "bf": "UK female", "bm": "UK male", "jf": "Japanese female"}


def label(voice: str) -> str:
    kind, name = voice.split("_", 1)
    return f"{name.title()} ({_KINDS[kind]})"


def kokoro_installed() -> bool:
    return (config.KOKORO_DIR / "kokoro-v1.0.onnx").exists() and (config.KOKORO_DIR / "voices-v1.0.bin").exists() \
        and config.KOKORO_PYTHON.exists()


def chatterbox_installed() -> bool:
    return config.CHATTERBOX_PYTHON.exists()


def preset(name: str) -> dict:
    """A preset's settings, untouched."""
    _, pitch, size, speed = PRESETS.get(name, PRESETS[DEFAULT])
    return {"preset": name, "extra": "", "amount": 0.0, "pitch": pitch, "size": size, "speed": speed}


def current() -> dict:
    """The saved voice, with anything missing or odd replaced by its preset's value."""
    saved = config.setting("voice", {})
    saved = saved if isinstance(saved, dict) else {}
    name = saved.get("preset")
    if name not in PRESETS and name != CHATTERBOX:
        name = DEFAULT
    if name != CHATTERBOX and not kokoro_installed():
        name = CHATTERBOX
    elif name == CHATTERBOX and not chatterbox_installed():
        name = DEFAULT
    out = preset(name)
    for key in ("amount", "pitch", "size", "speed"):
        if isinstance(saved.get(key), (int, float)) and saved.get("preset") == name:
            out[key] = float(saved[key])
    if saved.get("extra") in EXTRAS:
        out["extra"] = saved["extra"]
    return out


def mix(voice: dict) -> dict:
    """The preset's blend with the extra voice stirred in."""
    base = PRESETS.get(voice["preset"], PRESETS[DEFAULT])[0]
    amount = min(1.0, max(0.0, voice["amount"])) if voice["extra"] else 0.0
    out = {n: w * (1 - amount) for n, w in base.items()}
    if amount:
        out[voice["extra"]] = out.get(voice["extra"], 0) + amount
    return {n: round(w, 4) for n, w in out.items() if w > 0}
