"""How much of the Claude plan the app uses: tokens per day and per kind of call in usage.json, nothing about what was said.

Every Claude call is counted under one category (CATEGORIES): new input, input re-read from the cache, output, how many
calls, seconds and pictures. report() gives today and the last seven days, largest first."""

from __future__ import annotations

import json
import logging
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta

from . import config

log = logging.getLogger(__name__)
_lock = threading.Lock()
_here = threading.local()  # the category of the separate Claude Code runs (Process B) started from this thread

CONVERSATION, SPOKEN, OPENING, FAREWELL, CATCH_UP, OVERHEARD, SCREEN, PLANNING, VERIFYING, CURIOSITY, REFLECTION, PROJECTS, \
    SELF, OTHER = CATEGORIES = (
        "normal user conversation", "spoken conversation", "opening messages", "farewells", "catch-up messages",
        "overheard speech", "screen observations", "action planning", "action verification", "curiosity and research",
        "reflection", "personal projects", "self-improvement", "other")
_OLD = {"talking": "conversation (before categories)", "own sessions and jobs": "own time and jobs (before categories)"}
_FIELDS = ("times", "new", "re-read", "written", "seconds", "pictures")


def _load() -> dict:
    try:
        data = json.loads(config.USAGE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


@contextmanager
def working_on(category: str):
    """Separate Claude Code runs started inside this block count under `category`."""
    old, _here.what = getattr(_here, "what", None), category
    try:
        yield
    finally:
        _here.what = old


def current() -> str:
    return getattr(_here, "what", None) or OTHER


def count(usage, what: str, seconds: float = 0.0, picture: bool = False) -> int:
    """Note one answer. Returns how much Claude had to read for it: the size of the conversation, in tokens."""
    if not isinstance(usage, dict):
        return 0
    new, stored, cached, written = (int(usage.get(k) or 0) for k in (
        "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"))
    if not (new or stored or cached or written):
        return 0
    try:
        with _lock:
            days = _load()
            day = days.setdefault(f"{datetime.now():%Y-%m-%d}", {})
            for k, n in (("times", 1), ("new", new + stored), ("re-read", cached), ("written", written),
                         ("seconds", round(float(seconds), 1)), ("pictures", int(bool(picture)))):
                if n:
                    day[f"{what}: {k}"] = round((day.get(f"{what}: {k}") or 0) + n, 1)
            tmp = config.USAGE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(dict(sorted(days.items())[-60:]), indent=1), encoding="utf-8")
            tmp.replace(config.USAGE_FILE)
    except (OSError, TypeError, ValueError):
        log.exception("usage.json could not be written")
    return new + stored + cached


def totals(days: int = 1, until: datetime | None = None) -> dict[str, dict[str, float]]:
    """{category: {times, new, re-read, written, seconds, pictures}} over the last `days` days."""
    end = (until or datetime.now()).date()
    wanted = {f"{end - timedelta(days=i):%Y-%m-%d}" for i in range(days)}
    out: dict[str, dict[str, float]] = {}
    for day, values in _load().items():
        if day not in wanted or not isinstance(values, dict):
            continue
        for key, n in values.items():
            what, _, field = key.rpartition(": ")
            if field in _FIELDS and isinstance(n, (int, float)):
                what = _OLD.get(what, what)
                out.setdefault(what, dict.fromkeys(_FIELDS, 0))[field] += n
    return out


def _table(t: dict[str, dict[str, float]]) -> list[str]:
    total = lambda v: v["new"] + v["re-read"] + v["written"]
    whole = sum(total(v) for v in t.values()) or 1
    rows = [f"{what}: {v['times']:.0f} calls, {total(v) / 1000:,.0f}k tokens ({100 * total(v) / whole:.0f}%: new {v['new'] / 1000:,.0f}k, "
            f"re-read {v['re-read'] / 1000:,.0f}k, written {v['written'] / 1000:,.1f}k), {total(v) / max(v['times'], 1) / 1000:,.1f}k a call"
            + (f", {v['pictures']:.0f} with a picture" if v["pictures"] else "") + (f", {v['seconds'] / max(v['times'], 1):.1f} s a call" if v["seconds"] else "")
            for what, v in sorted(t.items(), key=lambda x: -total(x[1]))]
    calls = sum(v["times"] for v in t.values())
    sums = {f: sum(v[f] for v in t.values()) for f in _FIELDS}
    return [f"All: {calls:.0f} calls, {whole / 1000:,.0f}k tokens (new {sums['new'] / 1000:,.0f}k, re-read {sums['re-read'] / 1000:,.0f}k, "
            f"written {sums['written'] / 1000:,.1f}k), {whole / max(calls, 1) / 1000:,.1f}k a call", *rows] if calls else []


def report() -> str:
    """Today and the last seven days, by category, largest first."""
    parts = []
    for title, n in (("Today", 1), ("Last 7 days", 7)):
        rows = _table(totals(n))
        parts.append(f"{title}:\n" + ("\n".join(f"- {r}" for r in rows) if rows else "- nothing yet"))
    return "\n\n".join(parts)


def today() -> str:
    rows = _table(totals(1))
    return "\n".join(f"- {r}" for r in rows) if rows else "nothing yet today"
