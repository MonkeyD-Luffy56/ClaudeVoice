"""Claude Code as the brain: one long-lived `claude -p` process speaking stream-json.

Built-in tools are switched off (--tools ""), so Claude can only *propose* actions in its
JSON reply; actions.py decides what actually runs. The process keeps the conversation,
so follow-up questions have context. Uses your logged-in Claude Code account.
"""

from __future__ import annotations

import base64
import json
import logging
import queue
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import config, usage
from .memory import Memory

log = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class BrainError(RuntimeError):
    pass


class LimitError(BrainError):
    """The Claude plan is used up for now."""

    def __init__(self, back: datetime) -> None:
        self.back = f"{back:%I:%M %p}".lstrip("0")
        super().__init__(f"The Claude plan is used up until about {self.back}")


_LIMIT = re.compile(r"(?:hit|reached) your .*limit|usage limit", re.I)
_RESETS = re.compile(r"resets (?:at )?(\d{1,2})(?::(\d\d))?\s*([ap])m", re.I)
_back: datetime | None = None  # when the plan is usable again


def limit_ends(message: str, now: datetime) -> datetime:
    """When a "you've hit your limit, resets 6:20am" message says it's over; an hour from now if it doesn't say."""
    m = _RESETS.search(message)
    if not m or not 1 <= int(m[1]) <= 12 or int(m[2] or 0) > 59:
        return now + timedelta(hours=1)
    at = now.replace(hour=int(m[1]) % 12 + (12 if m[3].lower() == "p" else 0), minute=int(m[2] or 0), second=0, microsecond=0)
    if at <= now:
        at += timedelta(days=1)
    return at + timedelta(minutes=1) if at - now < timedelta(hours=6) else now + timedelta(minutes=10)


def limited() -> bool:
    """Is the plan used up? Then nothing unasked is sent to Claude; what the user asks for is still tried."""
    return _back is not None and datetime.now() < _back


class Brain:
    name, soft, hard = "live", 24_000, 48_000  # defaults; see __init__
    share = None  # another Brain whose instructions this one may reuse word for word (see _instructions)
    _text, _built = "", -1e9
    def __init__(self, model: str, prompt_file: Path, workdir: Path, log_file: Path, idle_reset: float = 0,
                 memory: Memory | None = None, extra=lambda: "", on_reply=lambda reply: None, name: str = "live") -> None:
        self.name = name  # each conversation has its own prompt file
        # tokens Claude re-reads with every message: start fresh past soft at a pause, always past hard. Each fresh start
        # takes the facts, the last lines you two said, her mood and what she's thinking about (memory.py, extra)
        self.soft, self.hard = 24_000, 48_000
        self.extra = extra  # more text for the system prompt, asked for at every fresh start
        self.on_reply = on_reply
        self.memory = memory
        self.idle_reset = idle_reset  # forget old context after this many idle seconds (saves tokens)
        self._last_ask = 0.0
        self.model = model
        self.prompt_file = prompt_file
        self.workdir = workdir
        self.log_file = log_file
        self.claude = shutil.which("claude")
        if not self.claude:
            raise BrainError("Claude Code ('claude') is not on PATH. Install it and run 'claude' once to sign in.")
        self._proc: subprocess.Popen | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.Lock()
        self._turns = 0
        self.max_turns = 10**9  # not by count: by measured size and pauses (soft, hard, idle_reset)
        self._closed = False
        self.conversation = 0  # goes up with every fresh start: what was sent before is unknown to the new one
        self.size = 0  # tokens Claude reads again with every message of this conversation

    def _stale(self) -> bool:
        """Is a fresh conversation cheaper than going on? Long ones are re-read with every message; the last lines and
        the facts go along to the new one (memory.py), so it still knows what you were talking about."""
        idle = time.monotonic() - self._last_ask
        return bool(self.idle_reset and idle > self.idle_reset) or self._turns >= self.max_turns \
            or self.size > self.soft and idle > 120 or self.size > self.hard

    def prepare(self) -> None:
        """Call before putting a message together: afterwards the conversation it will land in is settled."""
        with self._lock:
            if self._alive() and self._stale():
                log.info("Starting a fresh conversation (%d messages, %d tokens)", self._turns, self.size)
                self._stop()
            try:
                if not self._alive():
                    self._start()
            except (BrainError, OSError):
                log.exception("Claude Code could not be started")  # ask() tries again and reports it
            self._last_ask = time.monotonic()

    def keep_warm(self) -> None:
        """Always have a Claude Code process started and waiting, so a reply never pays the start-up
        time: start one now, and when the idle reset is due, swap in a fresh one in the background."""

        def loop() -> None:
            while not self._closed:
                if self._lock.acquire(blocking=False):
                    try:
                        if self._closed:
                            break
                        idle = time.monotonic() - self._last_ask
                        if self._alive() and self.idle_reset and idle > self.idle_reset:
                            log.info("Idle for a while: fresh conversation ready in the background")
                            self._stop()
                        if not self._alive():
                            self._start()
                            self._last_ask = time.monotonic()
                    except Exception:
                        log.exception("Could not pre-start Claude Code")
                    finally:
                        self._lock.release()
                time.sleep(10)

        threading.Thread(target=loop, name="claude-warm", daemon=True).start()

    # -- process ---------------------------------------------------------
    def _start(self) -> None:
        # in a file: with memory and identity added it can outgrow what a Windows command line allows
        prompt = self.log_file.with_name(f"prompt.{self.name}.tmp")
        prompt.write_text(self._instructions(), encoding="utf-8")
        cmd = [
            self.claude, "-p",
            "--model", self.model,
            *(["--effort", config.EFFORT] if config.EFFORT and "haiku" not in self.model else []),
            "--tools", "",
            "--strict-mcp-config",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--verbose",
            "--include-partial-messages",  # lets speech start before the reply is finished
            "--system-prompt-file", str(prompt),
        ]
        self._lines = queue.Queue()
        self._turns, self.size = 0, 0
        self.conversation += 1
        err = open(self.log_file.with_suffix(".claude-stderr.log"), "a", encoding="utf-8")
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=err,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            cwd=self.workdir,
            creationflags=_NO_WINDOW,
        )
        proc, lines = self._proc, self._lines

        def pump() -> None:
            for line in proc.stdout:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=pump, name="claude-out", daemon=True).start()
        log.info("Started Claude Code (%s), pid %s", self.model, self._proc.pid)

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def reset(self) -> None:
        """Start a fresh conversation."""
        with self._lock:
            self._stop()

    def close(self) -> None:
        self._closed = True
        with self._lock:
            self._stop()

    def _stop(self) -> None:
        if self._alive():
            try:
                self._proc.stdin.close()
                self._proc.wait(timeout=3)
            except Exception:
                self._proc.kill()
        self._proc = None

    # -- asking ----------------------------------------------------------
    def _instructions(self) -> str:
        """Her instructions, with her memory and state as of now. A conversation that shares (glances) takes the other's
        exact text if that one started in the last 50 minutes: Claude then reads it from its cache instead of
        storing it again, the biggest cost of a fresh start. Her state in it can be up to that old."""
        other = self.share
        if other is not None and other._alive() and time.monotonic() - other._built < 3000 and other._text:
            text = other._text
        else:
            text = self.prompt_file.read_text(encoding="utf-8") + self.extra() + (self.memory.prompt() if self.memory else "")
        self._text, self._built = text, time.monotonic()
        return text

    def busy(self) -> bool:
        return self._lock.locked()

    def idle(self) -> float:
        """Seconds since the last message, or 0 if no Claude Code process is running."""
        return time.monotonic() - self._last_ask if self._alive() else 0.0

    def ask(self, text: str, timeout: float = 120, image: bytes | None = None, on_partial=None, why: str = usage.CONVERSATION) -> str:
        """Send one message (optionally with a JPEG) and return Claude's reply text.
        on_partial(text_so_far) is called as the reply streams in. why: its category in usage.json."""
        global _back
        with self._lock:
            if self._alive() and self._stale():
                log.info("Starting a fresh conversation (%d messages, %d tokens)", self._turns, self.size)
                self._stop()
            self._last_ask = time.monotonic()
            for attempt in (1, 2):
                if not self._alive():
                    self._start()
                try:
                    self._turns += 1
                    reply = self._exchange(text, timeout, image, on_partial, why)
                    _back = None
                    if self.memory:
                        try:
                            self.memory.note(text, parse_reply(reply))
                        except Exception:
                            log.exception("Could not save memory")
                    try:
                        self.on_reply(parse_reply(reply))
                    except Exception:
                        log.exception("Could not take in the reply")
                    return reply
                except BrainError as exc:
                    log.warning("Claude Code exchange failed (%s), attempt %d", exc, attempt)
                    self._stop()
                    if _LIMIT.search(str(exc)):  # trying again wouldn't help
                        _back = limit_ends(str(exc), datetime.now())
                        raise LimitError(_back) from exc
            raise BrainError("Claude Code did not answer")

    def _exchange(self, text: str, timeout: float, image: bytes | None = None, on_partial=None, why: str = usage.CONVERSATION) -> str:
        began = time.monotonic()
        content: str | list = text
        if image:
            content = [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                               "data": base64.b64encode(image).decode()}},
                {"type": "text", "text": text},
            ]
        msg = {"type": "user", "message": {"role": "user", "content": content}}
        try:
            self._proc.stdin.write(json.dumps(msg) + "\n")
            self._proc.stdin.flush()
        except OSError as exc:
            raise BrainError(f"write failed: {exc}") from exc
        texts: list[str] = []
        partial = ""
        while True:
            try:
                line = self._lines.get(timeout=timeout)
            except queue.Empty:
                raise BrainError("timed out") from None
            if line is None:
                raise BrainError("Claude Code exited")
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = event.get("type")
            if kind == "stream_event":
                ev = event.get("event") or {}
                if ev.get("type") == "message_start":
                    partial = ""
                delta = ev.get("delta") or {}
                if ev.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                    partial += delta.get("text", "")
                    if on_partial:
                        try:
                            on_partial(partial)
                        except Exception:
                            log.exception("on_partial failed")
                continue
            if kind == "assistant":
                for block in event.get("message", {}).get("content", []) or []:
                    if block.get("type") == "text":
                        texts.append(block.get("text", ""))
            elif kind == "result":
                if why in (usage.CONVERSATION, usage.SPOKEN) and parse_reply(str(event.get("result") or "")).get("actions"):
                    why = usage.PLANNING  # a request that turned into things to do on the PC
                self.size = usage.count(event.get("usage"), why, time.monotonic() - began, bool(image)) or self.size
                if event.get("is_error"):
                    raise BrainError(str(event.get("result") or event.get("subtype")))
                return (event.get("result") or "\n".join(texts)).strip()


def parse_reply(raw: str) -> dict:
    """Pull the JSON object out of Claude's reply; fall back to speaking the raw text."""
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        try:
            data = json.loads(raw[start : end + 1])
            if isinstance(data, dict):
                data.setdefault("say", "")
                actions = data.get("actions")
                data["actions"] = actions if isinstance(actions, list) else []
                data["need_output"] = bool(data.get("need_output"))
                return data
        except json.JSONDecodeError:
            pass
    return {"say": raw, "actions": [], "need_output": False}
