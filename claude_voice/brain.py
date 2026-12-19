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
from pathlib import Path

from . import config

log = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class BrainError(RuntimeError):
    pass


_SECRET = re.compile(r"(password|passcode|\bpin\b|otp|api[ _-]?key|token|secret|cvv|card number)", re.I)


class Memory:
    """What Claude keeps between conversations, in memory.json: facts about the user (Claude adds and
    removes them with "remember" / "forget" in its replies) and the last few things you both said,
    so a fresh conversation (after a restart or an idle reset) picks up where you left off."""

    def __init__(self, path: Path, max_facts: int = 80, max_recent: int = 16) -> None:
        self.path, self.max_facts, self.max_recent = path, max_facts, max_recent
        self.facts: list[str] = []
        self.recent: list[list[str]] = []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.facts, self.recent = list(data.get("facts", [])), list(data.get("recent", []))
        except (OSError, ValueError):
            pass

    def prompt(self) -> str:
        parts = ["\n\n# Your memory (kept across restarts)"]
        parts.append("Facts about the user:\n" + ("\n".join(f"- {f}" for f in self.facts) or "(none yet)"))
        if self.recent:
            lines = [f"{'User' if who == 'user' else 'You'}: {what}" for who, what in self.recent]
            parts.append("The last things you two said, before this conversation started (carry on naturally; "
                         "don't recap them unless it fits):\n" + "\n".join(lines))
        return "\n\n".join(parts)

    def note(self, message: str, raw_reply: str) -> None:
        reply = parse_reply(raw_reply)
        said = re.sub(r"\[[^\]]*\]", "", " ".join(line for line in message.splitlines()
                                                 if not line.lstrip().startswith("[") and "same JSON format" not in line)).strip()
        changed = False
        if said:
            self.recent.append(["user", said[:300]])
        if str(reply.get("say") or "").strip() and (said or not message.startswith("[Observation")):
            self.recent.append(["you", re.sub(r"\s*\[[a-z ]+\]", "", str(reply["say"]))[:300]])
        if said or reply.get("say"):
            self.recent, changed = self.recent[-self.max_recent:], True
        for words in reply.get("forget") or []:
            w = str(words).lower().strip()
            if w:
                keep = [f for f in self.facts if w not in f.lower()]
                changed |= len(keep) != len(self.facts)
                self.facts = keep
        for fact in reply.get("remember") or []:
            fact = str(fact).strip()[:200]
            if fact and not _SECRET.search(fact) and fact.lower() not in (f.lower() for f in self.facts):
                self.facts = (self.facts + [fact])[-self.max_facts:]
                log.info("Remembered: %s", fact)
                changed = True
        if changed:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"facts": self.facts, "recent": self.recent}, ensure_ascii=False, indent=1),
                           encoding="utf-8")
            tmp.replace(self.path)


class Brain:
    def __init__(self, model: str, prompt_file: Path, workdir: Path, log_file: Path, idle_reset: float = 0,
                 memory_file: Path | None = None) -> None:
        self.memory = Memory(memory_file) if memory_file else None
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
        self.max_turns = 40  # start fresh after this many messages, so old context doesn't pile up
        self._closed = False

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
            "--system-prompt", self.prompt_file.read_text(encoding="utf-8") + (self.memory.prompt() if self.memory else ""),
        ]
        self._lines = queue.Queue()
        self._turns = 0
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
    def busy(self) -> bool:
        return self._lock.locked()

    def ask(self, text: str, timeout: float = 120, image: bytes | None = None, on_partial=None) -> str:
        """Send one message (optionally with a JPEG) and return Claude's reply text.
        on_partial(text_so_far) is called as the reply streams in."""
        with self._lock:
            if self.idle_reset and self._alive() and time.monotonic() - self._last_ask > self.idle_reset:
                log.info("Idle for a while: starting a fresh conversation")
                self._stop()
            elif self._alive() and self._turns >= self.max_turns:
                log.info("Long conversation: starting a fresh one")
                self._stop()
            self._last_ask = time.monotonic()
            for attempt in (1, 2):
                if not self._alive():
                    self._start()
                try:
                    self._turns += 1
                    reply = self._exchange(text, timeout, image, on_partial)
                    if self.memory:
                        try:
                            self.memory.note(text, reply)
                        except Exception:
                            log.exception("Could not save memory")
                    return reply
                except BrainError as exc:
                    log.warning("Claude Code exchange failed (%s), attempt %d", exc, attempt)
                    self._stop()
            raise BrainError("Claude Code did not answer")

    def _exchange(self, text: str, timeout: float, image: bytes | None = None, on_partial=None) -> str:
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
