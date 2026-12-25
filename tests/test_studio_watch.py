"""Her window sessions: long material is cut down locally to what matters, before Claude sees it."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from claude_voice.studio import _relevant  # noqa: E402


def test_long_material_keeps_the_start_and_what_matters(tmp=None):
    filler = " ".join(f"Sentence {i} is about the weather and nothing else." for i in range(400))
    text = "Intro: this talk is about octopus arms. " + filler[:6000] + " Octopus arms can taste what they touch. " + filler[6000:]
    out = _relevant(text, "how do octopus arms sense things", 2500)
    assert len(out) <= 2700 and out.startswith("Intro") and "Octopus arms can taste what they touch." in out and "[...]" in out
    assert _relevant("short text", "anything", 2500) == "short text"
