"""Starts the app once after a change to its code, and puts the old files back if it doesn't come up.

Run by selfwork.restart() as: python guard.py <app folder> <backup of the old files> <process id of the old copy>
It uses nothing of the app itself, so a broken change can't break it. It ends as soon as the app has started, or when
you close the app: it never keeps the app running or starts it a second time after you quit.
"""

import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

WAIT, STEADY = 180, 15  # seconds to get ready, and to stay up afterwards


def note(root: Path, text: str) -> None:
    with (root / "claude_voice.log").open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S},000 INFO guard: {text}\n")


def undo(root: Path, backup: Path) -> None:
    """Put back the files a change replaced, and take away the ones it added."""
    change = json.loads((backup / "change.json").read_text(encoding="utf-8"))
    for name in change["files"]:
        target = (root / name).resolve()
        if root.resolve() not in target.parents:
            continue
        if name in change["added"]:
            target.unlink(missing_ok=True)
        else:
            tmp = target.with_suffix(".old")
            tmp.write_bytes((backup / name).read_bytes())
            tmp.replace(target)
    (backup / "change.json").replace(backup / "undone.json")
    try:
        with (root / "workshop" / "Development history.md").open("a", encoding="utf-8") as f:
            f.write(f"- {datetime.now():%d %b %Y %H:%M}: **undone**: {change['title']}\n")
    except OSError:
        pass


def start(root: Path, pid: int) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-m", "claude_voice.app", "--after", str(pid)], cwd=root, creationflags=0x08000000)


def watch(root: Path, app: subprocess.Popen, began: str, wait: float = WAIT, steady: float = STEADY) -> str:
    """"ready", "closed" (by you) or "broken"."""
    until, ready = time.monotonic() + wait, None
    while time.monotonic() < until:
        time.sleep(0.5)
        try:
            s = json.loads((root / "session.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            s = {}
        mine = str(s.get("started") or "") >= began
        if mine and s.get("closed"):
            return "closed"
        if app.poll() is not None:
            return "broken"
        if mine and s.get("ready"):
            ready = ready or time.monotonic()
            if time.monotonic() - ready > steady:
                return "ready"
    return "broken"


def main(root: Path, backup: Path, pid: int) -> int:
    began = datetime.now().isoformat(timespec="seconds")
    app = start(root, pid)
    how = watch(root, app, began)
    if how != "broken":
        note(root, f"the changed app: {how}")
        return 0
    note(root, "the changed app didn't start properly; putting the old files back")
    try:
        with (root / "workshop" / "Development history.md").open("a", encoding="utf-8") as f:
            f.write(f"- {datetime.now():%d %b %Y %H:%M}: **rolled back**: the app didn't start properly with it\n")
    except OSError:
        pass
    if app.poll() is None:  # only the copy started above, with its helpers
        subprocess.run(["taskkill", "/PID", str(app.pid), "/T", "/F"], creationflags=0x08000000, capture_output=True)
    undo(root, backup)
    start(root, app.pid)
    return 1


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])))
