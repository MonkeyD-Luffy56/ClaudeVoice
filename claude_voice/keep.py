"""Continuity: how the last session ended, and dated backups you can go back to.

session.json says whether the app is running, since when, and what it's in the middle of. If it isn't marked as
closed at the next start, the last session ended without warning, and unfinished work is told instead of lost.

Backups are plain copies in the backups folder, made once a day and before a restore. Restoring is only ever
started by you, from the menu. Nothing here keeps the app alive, copies it anywhere else or resists being closed.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import zipfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger(__name__)
FILES = ("identity.json", "heart.json", "curiosity.json", "together.json", "chat.json", "outcomes.json", "expressions.json", "plans.json", "room.json", "ventures.json")  # and memory.db
DATABASE = "memory.db"
_DAYS, _WEEKS = 7, 4  # the newest seven, then one a week for four more weeks
_NAME = re.compile(r"\d{4}-\d\d-\d\d \d\d\.\d\d\.\d\d$")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _booted() -> datetime:
    k32 = ctypes.windll.kernel32
    k32.GetTickCount64.restype = ctypes.c_ulonglong
    return datetime.now() - timedelta(milliseconds=k32.GetTickCount64())


def _write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


class Session:
    """This run of the app, and what's known about the one before it."""

    def __init__(self, path: Path) -> None:
        self.path, self._lock, self._seen = path, threading.Lock(), time.monotonic()
        try:
            self.before = json.loads(path.read_text(encoding="utf-8"))
            datetime.fromisoformat(self.before["started"]), datetime.fromisoformat(self.before["seen"])
        except (OSError, ValueError, KeyError, TypeError):
            self.before = {}
        self.data = {"started": _now(), "seen": _now(), "closed": "", "doing": ""}
        self._save()

    def _save(self) -> None:
        try:
            _write(self.path, self.data)
        except OSError:
            log.exception("session.json could not be written")

    def doing(self, what: str) -> None:
        """The work in progress ("" when it's finished), so it isn't lost if the app stops."""
        with self._lock:
            self.data.update(doing=what[:200], seen=_now())
            self._save()

    def ready(self) -> None:
        """Everything has started (guard.py waits for this after a change to the app)."""
        with self._lock:
            self.data.update(ready=_now())
            self._save()

    def seen(self) -> None:
        """Still running: noted every five minutes."""
        if time.monotonic() - self._seen > 300:
            with self._lock:
                self._seen = time.monotonic()
                self.data.update(seen=_now(), closed="")  # a shutdown may have been called off
                self._save()

    def close(self) -> None:
        with self._lock:
            if not self.data["closed"]:
                self.data.update(seen=_now(), closed=_now())
                self._save()

    # -- the one before ----------------------------------------------------------------------------
    def ended(self) -> str:
        """"first", "closed", "pc" (the PC went off with the app running) or "sudden"."""
        if not self.before:
            return "first"
        if self.before.get("closed"):
            return "closed"
        return "pc" if _booted() > datetime.fromisoformat(self.before["seen"]) else "sudden"

    def unfinished(self) -> str:
        return str(self.before.get("doing") or "")

    def prompt(self) -> str:
        out = f"\n\n# Continuity\nThis session of the app started on {self.data['started'].replace('T', ' ')[:16]}."
        if self.before:
            how = {"closed": "was closed normally", "pc": "ended when the PC was shut down or restarted",
                   "sudden": "stopped without being closed (a crash, or the app was ended from outside; you don't know which)"}
            out += (f" The one before ran from {self.before['started'].replace('T', ' ')[:16]} to about "
                    f"{(self.before.get('closed') or self.before['seen']).replace('T', ' ')[:16]} and {how[self.ended()]}.")
        if self.unfinished():
            out += f" It was in the middle of this, which never finished: {self.unfinished()}."
        return out


class Backups:
    def __init__(self, root: Path, folder: Path, projects: Path | None = None) -> None:
        self.root, self.folder, self._lock = root, folder, threading.Lock()
        self.projects = projects  # the files of its own projects, zipped along (not restored by itself: you can open the zip)

    def names(self) -> list[str]:
        """The backups there are, newest first."""
        try:
            return sorted((p.name for p in self.folder.iterdir() if p.is_dir() and _NAME.match(p.name)), reverse=True)
        except OSError:
            return []

    def due(self) -> bool:
        names = self.names()
        return not names or datetime.now() - self._when(names[0]) > timedelta(hours=20)

    @staticmethod
    def _when(name: str) -> datetime:
        return datetime.strptime(name, "%Y-%m-%d %H.%M.%S")

    def make(self) -> str:
        """Copy everything that makes it who it is; returns the backup's name. Damaged files raise an error."""
        with self._lock:
            name = f"{datetime.now():%Y-%m-%d %H.%M.%S}"
            part, done = self.folder / f".{name}.part", self.folder / name
            if done.exists():
                return name
            shutil.rmtree(part, ignore_errors=True)
            part.mkdir(parents=True)
            try:
                for f in FILES:
                    if (src := self.root / f).exists():
                        text = src.read_text(encoding="utf-8")
                        json.loads(text)
                        (part / f).write_text(text, encoding="utf-8")
                if (self.root / DATABASE).exists():
                    with closing(sqlite3.connect(self.root / DATABASE)) as db, \
                            closing(sqlite3.connect(part / DATABASE)) as copy:
                        db.backup(copy)
                        if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                            raise ValueError("memory.db is damaged")
                self._zip_projects(part / "projects.zip")
                part.replace(done)
            except BaseException:
                shutil.rmtree(part, ignore_errors=True)
                raise
            self._prune()
        log.info("Backup made: %s", name)
        return name

    def _zip_projects(self, to: Path) -> None:
        files = [p for p in self.projects.rglob("*") if p.is_file() and not p.is_symlink()] if self.projects and self.projects.is_dir() else []
        if not files:
            return
        if sum(p.stat().st_size for p in files) > 50_000_000:
            log.warning("Its own projects are over 50 MB, so they aren't in this backup")
            return
        with zipfile.ZipFile(to, "w", zipfile.ZIP_DEFLATED) as z:
            for p in files:
                z.write(p, p.relative_to(self.projects))

    def _prune(self) -> None:
        names = self.names()
        keep = set(names[:_DAYS])
        weeks: dict[tuple, str] = {}
        for n in names[_DAYS:]:
            weeks.setdefault(tuple(self._when(n).isocalendar())[:2], n)
        keep |= set(list(weeks.values())[:_WEEKS])
        for n in names:
            if n not in keep:
                shutil.rmtree(self.folder / n, ignore_errors=True)

    # -- going back --------------------------------------------------------------------------------
    def ask_restore(self, name: str) -> None:
        """Back up what there is now, then have the next start put `name` in place."""
        if name not in self.names():
            raise ValueError("there's no such backup")
        self.make()
        if name not in self.names():
            raise ValueError("that backup has just been replaced by a newer one")
        (self.folder / "restore.txt").write_text(name, encoding="utf-8")

    def restore_asked(self) -> str:
        """At the start, before anything is opened: carry out the restore you asked for. Returns its name."""
        ask = self.folder / "restore.txt"
        try:
            name = ask.read_text(encoding="utf-8").strip()
            ask.unlink()
        except OSError:
            return ""
        if name not in self.names():
            return ""
        src = self.folder / name
        new = [f for f in (*FILES, DATABASE) if (src / f).exists()]
        try:
            for f in new:  # all copies first, so a full disk can't leave half of it
                shutil.copy2(src / f, self.root / f"{f}.restoring")
            if DATABASE in new:
                for extra in ("-wal", "-shm"):
                    (self.root / (DATABASE + extra)).unlink(missing_ok=True)
            for f in new:
                os.replace(self.root / f"{f}.restoring", self.root / f)
        except OSError:
            log.exception("The backup could not be restored")
            return ""
        finally:
            for f in new:
                (self.root / f"{f}.restoring").unlink(missing_ok=True)
        log.info("Restored the backup of %s", name)
        return name
