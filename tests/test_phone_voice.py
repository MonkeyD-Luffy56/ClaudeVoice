"""The phone's Voice screen: her PC voice read and saved through the phone server."""

import json
from types import SimpleNamespace

from claude_voice import config, remote, voices


def test_voice_settings_saved_from_phone(tmp):
    saved = {}
    old = config.save_setting, config.setting
    config.save_setting = lambda k, v: saved.__setitem__(k, v)
    config.setting = lambda k, d=None: saved.get(k, d)
    kok = voices.kokoro_installed
    voices.kokoro_installed = lambda: True
    try:
        told = []
        a = SimpleNamespace(speaker=SimpleNamespace(set_voice=told.append))
        name = list(voices.PRESETS)[1]
        out = remote.save_voice(a, {"preset": name, "extra": "bf_emma", "amount": 0.3, "pitch": 99, "speed": "fast"})
        v = saved["voice"]
        assert v["preset"] == name and v["extra"] == "bf_emma" and v["amount"] == 0.3
        assert v["pitch"] == 10  # held to the slider's range
        assert v["speed"] == voices.preset(name)["speed"]  # nonsense falls back to the preset's own
        assert told and told[-1]["preset"] == name and out["current"]["preset"] == name
        assert remote.save_voice(a, {"preset": "nope"}) == {"error": "unknown voice"}
        assert remote.save_voice(a, {"preset": name, "extra": "../../x"})["current"]["extra"] == ""
        json.dumps(remote.voice_settings())
        assert remote.natural_wav(SimpleNamespace(), "hi") is None  # no offline voice: the phone falls back
    finally:
        config.save_setting, config.setting = old
        voices.kokoro_installed = kok
