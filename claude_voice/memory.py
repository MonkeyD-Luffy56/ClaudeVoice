"""What the companion remembers between conversations, in a small SQLite file (memory.db).

Nothing here is loaded whole. A fresh conversation starts with the facts used most recently and the last few
things you both said; each message then brings along only the older facts and conversations that share its
words. Old conversations are kept as short digests (written during reflection, see studio.py) and their
word-for-word lines are dropped after a month.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger(__name__)

SECRET = re.compile(r"(password|passcode|\bpin\b|\botp\b|api[ _-]?key|token|secret|\bcvv\b|card number)", re.I)
CORE = 20  # facts every conversation starts with
RECENT = 10  # lines of the last conversation it starts with
_KEEP_DAYS = 30
_MAX_FACTS = 600
_COMMON = set("about after again also been before being could does doing done down even ever every first from give going "
              "good have here into just know like look make many more much need only open other over please really said "
              "same should show some still such sure take tell than that their them then there these they thing think "
              "this those time today user very want well were what when where which while will with work would your "
              "juniper claude".split())


def _words(text: str) -> list[str]:
    return list(dict.fromkeys(w for w in re.findall(r"[^\W_]+", text.lower()) if len(w) > 3 and w not in _COMMON))


_NOT = re.compile(r"\b(not|no|never)\b|n't", re.I)


def _same(a: str, b: str) -> bool:
    """The same fact in slightly different words. Other numbers or a "not" make it a different one."""
    if a.strip().lower() == b.strip().lower():
        return True
    if re.findall(r"\d+", a) != re.findall(r"\d+", b) or bool(_NOT.search(a)) != bool(_NOT.search(b)):
        return False
    x, y = set(re.findall(r"\w+", a.lower())), set(re.findall(r"\w+", b.lower()))
    return len(x & y) >= 0.9 * max(len(x), len(y), 1)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Memory:
    def __init__(self, path: Path, old_file: Path | None = None) -> None:
        self.path, self._lock = path, threading.RLock()
        self.said = 0  # how many things you said since the app started
        self._shown: set[int] = set()  # facts already given in this conversation (digests as negative numbers)
        try:
            self._open()
        except sqlite3.DatabaseError:
            log.exception("memory.db could not be read; keeping it as memory.bad.db")
            self.db.close()
            path.replace(path.with_suffix(".bad.db"))
            self._open()
        if old_file is not None and old_file.exists():
            self._bring_over(old_file)

    def _open(self) -> None:
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.db.executescript("""
            PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA cache_size=-512;
            CREATE TABLE IF NOT EXISTS facts(id INTEGER PRIMARY KEY, text TEXT, added TEXT, used TEXT);
            CREATE TABLE IF NOT EXISTS talk(id INTEGER PRIMARY KEY, at TEXT, who TEXT, text TEXT, digested INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS digests(id INTEGER PRIMARY KEY, at TEXT, text TEXT);
            CREATE TABLE IF NOT EXISTS documents(path TEXT PRIMARY KEY, page INTEGER, at TEXT);
            CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(text, kind UNINDEXED, ref UNINDEXED);
        """)

    def close(self) -> None:
        with self._lock:
            self.db.close()

    def _bring_over(self, old: Path) -> None:
        """Move memory.json, the format used before, in here once. The old file is kept under another name."""
        try:
            data = json.loads(old.read_text(encoding="utf-8"))
            facts, recent = list(data.get("facts", [])), list(data.get("recent", []))
            for fact in facts:
                self.remember(str(fact))
            for who, text in recent:
                self._say(str(who), str(text))
        except (OSError, ValueError, TypeError, AttributeError):
            log.exception("memory.json could not be moved into memory.db")
            return
        old.replace(old.with_name("memory.before-sqlite.json"))
        log.info("Moved %d facts and %d lines into memory.db", len(facts), len(recent))

    # -- putting in ------------------------------------------------------------------------------
    def _say(self, who: str, text: str) -> None:
        self.db.execute("INSERT INTO talk(at, who, text) VALUES(?,?,?)", (_now(), who, text[:300]))

    def remember(self, fact: str) -> bool:
        fact = " ".join(fact.split())[:200]
        if not fact or SECRET.search(fact):
            return False
        with self._lock:
            for fid, text in self.db.execute("SELECT id, text FROM facts").fetchall():
                if _same(text, fact):
                    self.db.execute("UPDATE facts SET used=? WHERE id=?", (_now(), fid))
                    return False
            fid = self.db.execute("INSERT INTO facts(text, added, used) VALUES(?,?,?)", (fact, _now(), _now())).lastrowid
            self.db.execute("INSERT INTO words VALUES(?, 'fact', ?)", (fact, fid))
            for (old,) in self.db.execute("SELECT id FROM facts ORDER BY used DESC, id DESC LIMIT -1 OFFSET ?",
                                          (_MAX_FACTS,)).fetchall():
                self._drop(old)
            self._shown.add(fid)
        log.info("Remembered: %s", fact)
        return True

    def _drop(self, fid: int) -> None:
        self.db.execute("DELETE FROM facts WHERE id=?", (fid,))
        self.db.execute("DELETE FROM words WHERE kind='fact' AND ref=?", (fid,))

    def forget(self, words: str) -> int:
        """Delete facts, digests and lines of conversation that contain these words."""
        w = words.lower().strip()
        if len(w) < 2:
            return 0
        with self._lock:
            gone = [i for i, t in self.db.execute("SELECT id, text FROM facts").fetchall() if w in t.lower()]
            for fid in gone:
                self._drop(fid)
            for i, t in self.db.execute("SELECT id, text FROM digests").fetchall():
                if w in t.lower():
                    self.db.execute("DELETE FROM digests WHERE id=?", (i,))
                    self.db.execute("DELETE FROM words WHERE kind='digest' AND ref=?", (i,))
            for (p,) in self.db.execute("SELECT path FROM documents").fetchall():
                if w in Path(p).name.lower():
                    self.db.execute("DELETE FROM documents WHERE path=?", (p,))
            for i, t in self.db.execute("SELECT id, text FROM talk").fetchall():
                if w in t.lower():
                    self.db.execute("DELETE FROM talk WHERE id=?", (i,))
        return len(gone)

    def opened(self, path: str, page: int) -> None:
        """Remember where a document is and which page was open (not what's in it)."""
        with self._lock:
            self.db.execute("INSERT OR REPLACE INTO documents VALUES(?,?,?)", (path, page, _now()))
            self.db.execute("DELETE FROM documents WHERE path NOT IN (SELECT path FROM documents ORDER BY at DESC LIMIT 100)")

    def documents(self, most: int = 10) -> list[tuple[str, int, str]]:
        """(path, page, when) of documents opened lately, newest first."""
        with self._lock:
            return self.db.execute("SELECT path, page, at FROM documents ORDER BY at DESC, rowid DESC LIMIT ?", (most,)).fetchall()

    def note(self, message: str, reply: dict) -> None:
        """Take in one exchange: what you said, what it said, and what it wants to keep or forget."""
        said = re.sub(r"\[[^\]]*\]", "", " ".join(line for line in message.splitlines()
                                                 if not line.lstrip().startswith("[") and "same JSON format" not in line)).strip()
        forget, keep = reply.get("forget"), reply.get("remember")
        forget, keep = forget if isinstance(forget, list) else [], keep if isinstance(keep, list) else []
        with self._lock:
            for words in forget:
                self.forget(str(words))
            if said:
                self.said += 1
                if not forget:
                    self._say("user", said)
            say = re.sub(r"\s*\[[a-z ]+\]", "", str(reply.get("say") or "")).strip()
            if say and (said or not message.startswith("[Observation")):
                self._say("you", say)
            for fact in keep:
                self.remember(str(fact))

    # -- getting out -----------------------------------------------------------------------------
    def facts(self, most: int = -1) -> list[str]:
        with self._lock:
            return [t for (t,) in self.db.execute("SELECT text FROM facts ORDER BY used DESC, id DESC LIMIT ?", (most,))]

    def prompt(self) -> str:
        """The start of a conversation: the core facts and the end of the last conversation."""
        with self._lock:
            core = self.db.execute("SELECT id, text FROM facts ORDER BY used DESC, id DESC LIMIT ?", (CORE,)).fetchall()
            total = self.db.execute("SELECT count(*) FROM facts").fetchone()[0]
            talk = self.db.execute("SELECT who, text FROM talk ORDER BY id DESC LIMIT ?", (RECENT,)).fetchall()[::-1]
            self._shown = {i for i, _ in core}
        parts = ["\n\n# Your memory (kept across restarts)",
                 "Facts about the user:\n" + ("\n".join(f"- {t}" for _, t in core) or "(none yet)")
                 + (f"\n({total - len(core)} older facts aren't listed; the ones that fit a message come with it.)"
                    if total > len(core) else "")]
        if talk:
            parts.append("The last things you two said, before this conversation started (carry on naturally; "
                         "don't recap them unless it fits):\n"
                         + "\n".join(f"{'User' if who == 'user' else 'You'}: {t}" for who, t in talk))
        return "\n\n".join(parts)

    def relevant(self, text: str, most: int = 4) -> list[str]:
        """Older facts and digests that share words with text, each given once per conversation."""
        words = _words(text)[:14]
        if not words:
            return []
        out = []
        with self._lock:
            found = self.db.execute("SELECT kind, ref, text FROM words WHERE words MATCH ? ORDER BY rank LIMIT 12",
                                    (" OR ".join(f'"{w}"' for w in words),)).fetchall()
            for kind, ref, t in found:
                key = int(ref) if kind == "fact" else -int(ref)
                if key in self._shown or len(out) >= most:
                    continue
                self._shown.add(key)
                if kind == "fact":
                    self.db.execute("UPDATE facts SET used=? WHERE id=?", (_now(), ref))
                out.append(t)
        return out

    # -- compressing -----------------------------------------------------------------------------
    def undigested(self, most: int = 60) -> tuple[str, int]:
        """What was said since the last digest, and the number of its last line."""
        with self._lock:
            rows = self.db.execute("SELECT id, at, who, text FROM talk WHERE NOT digested ORDER BY id DESC LIMIT ?",
                                   (most,)).fetchall()[::-1]
        return "\n".join(f"{at[:10]} {'User' if who == 'user' else 'You'}: {t}" for _, at, who, t in rows), \
            rows[-1][0] if rows else 0

    def digest(self, text: str, upto: int) -> None:
        """Keep a short summary of the talk up to that line; its lines can go once they're a month old."""
        text = " ".join(text.split())[:400]
        with self._lock:
            if text and not SECRET.search(text):
                text = f"{datetime.now():%d %b %Y}: {text}"
                ref = self.db.execute("INSERT INTO digests(at, text) VALUES(?,?)", (_now(), text)).lastrowid
                self.db.execute("INSERT INTO words VALUES(?, 'digest', ?)", (text, ref))
                self.db.execute("UPDATE talk SET digested=1 WHERE id<=?", (upto,))
            old = (datetime.now() - timedelta(days=_KEEP_DAYS)).isoformat(timespec="seconds")
            self.db.execute("DELETE FROM talk WHERE digested AND at<?", (old,))
            self.db.execute("DELETE FROM talk WHERE id NOT IN (SELECT id FROM talk ORDER BY id DESC LIMIT 3000)")
