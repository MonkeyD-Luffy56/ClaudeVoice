"""The assistant's personality for replies made on the PC (no Claude call).

An original character in the spirit of the deadpan research-partner AIs of sci-fi anime: calm,
analytical, dry, fond of odds and hypotheses, teasing but loyal. The same personality is
described to Claude in system_prompt.md.
"""

from __future__ import annotations

import random
from datetime import datetime

QUIP_CHANCE = 0.45

GREETINGS = [
    "Online. All systems nominal.",
    "Back. What are we investigating today?",
    "Systems up. Probability of a productive day: let's say forty percent.",
    "I'm here. Say my name when you need me.",
]
STARTUP_LATE = ["Online. It's very late, for the record.",
                "I'm up. So are you, which is statistically concerning."]


def greeting() -> str:
    h = datetime.now().hour
    return random.choice(STARTUP_LATE if 0 <= h < 5 else GREETINGS)


_QUIPS = {
    "open": ["{x}, coming up.", "Opening {x}.", "{x}. Try to stay on task.", "{x}. Done."],
    "close": ["{x} closed.", "{x} is gone.", "Closed {x}. It had a good run.", "{x} terminated."],
    "find": ["Found it in {where}. It wasn't hiding very well.", "Located: {where}."],
    "search": ["Searching for {q}.", "Looking up {q}.", "Running a search on {q}."],
    "time_late": ["It's {t}. Sleep would improve your odds tomorrow.", "It's {t}. Just noting it."],
    "battery_low": [" I'd plug in soon.", " Odds of a sudden shutdown are climbing."],
    "sent": ["Sent to {name}.", "Done. {name} has it."],
}


def line(kind: str, plain: str, **kw) -> str:
    """Usually the plain reply; sometimes a drier variant."""
    if kind in _QUIPS and random.random() < QUIP_CHANCE:
        return random.choice(_QUIPS[kind]).format(**kw)
    return plain


def extra(kind: str) -> str:
    """An add-on remark for special situations (always used when the situation applies)."""
    return random.choice(_QUIPS[kind]) if kind in _QUIPS else ""
