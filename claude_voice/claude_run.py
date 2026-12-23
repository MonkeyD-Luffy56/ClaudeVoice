"""One separate Claude Code run with a fixed, small set of tools. Used for its own time and for project work."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from . import config, usage

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class RunError(RuntimeError):
    pass


def parse(raw: str) -> dict:
    start, end = raw.find("{"), raw.rfind("}")
    try:
        data = json.loads(raw[start:end + 1]) if start != -1 else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def run(system: str, message: str, folder: Path, tools: str = "", flags: tuple = (), timeout: float = 300,
        effort: str = "", started=lambda proc: None, images: list[bytes] | None = None) -> dict:
    """Run Claude Code in `folder` and return the JSON object it answers with. No settings, memory files,
    plugins or connectors are loaded, and nothing is kept of the session. `images` (JPEG) go along with the message."""
    claude = shutil.which("claude")
    if not claude:
        raise RunError("Claude Code is not installed")
    config.WORKSHOP.mkdir(exist_ok=True)
    prompt = config.WORKSHOP / f".prompt-{os.getpid()}-{id(message)}.tmp"
    prompt.write_text(system, encoding="utf-8")
    effort = effort or config.EFFORT
    cmd = [claude, "-p", "--safe-mode", "--strict-mcp-config", "--no-session-persistence", "--model", config.MODEL,
           *(["--effort", effort] if effort and "haiku" not in config.MODEL else []),
           "--tools", tools, "--system-prompt-file", str(prompt), *flags,
           *(("--input-format", "stream-json", "--output-format", "stream-json", "--verbose") if images else ("--output-format", "json"))]
    if images:
        message = json.dumps({"type": "user", "message": {"role": "user", "content": [
            *({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(b).decode()}}
              for b in images), {"type": "text", "text": message}]}}) + "\n"
    proc, began = None, time.monotonic()
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace", cwd=folder, creationflags=_NO_WINDOW,
                                env={**os.environ, "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"})
        started(proc)
        out, err = proc.communicate(message, timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise RunError("took too long") from None
    finally:
        prompt.unlink(missing_ok=True)
    result = parse(out) if not images else next((e for e in map(parse, reversed(out.splitlines())) if e.get("type") == "result"), {})
    usage.count(result.get("usage"), usage.current(), time.monotonic() - began, bool(images))
    if result.get("is_error") or not result.get("result"):
        raise RunError(str(result.get("result") or err or "stopped before finishing").strip()[:200])
    data = parse(str(result["result"]))
    if not data:
        raise RunError("the answer wasn't in the expected form")
    return data
