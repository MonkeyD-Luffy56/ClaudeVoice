"""Changes the companion proposes to its own app. It works on a copy; you decide.

    copy of the source -> one small change -> checks and tests in the sandbox -> proposal.json -> you look and click
    Apply in the menu -> originals copied to backups/code -> files written -> restart, watched by guard.py

- Only the files in MAY_CHANGE can be part of a proposal. Everything that decides what it's allowed to do, who it is, how
  it's backed up or how code is run is left out: for those it can only write down a suggestion.
- Lines that reach for the system (processes, network, files, eval...) aren't accepted even in those files.
- Nothing is applied by voice: a video could say "yes". With the menu switch on (the default), a proposal in these files (under
  200 lines, tests passing, existing tests not weakened) is applied by itself while you're away:
  away, if the menu switch is on: backed up first, restarted under guard.py, told to you after, undoable from the menu.
- Every step is written to the workshop's "Development history.md".
- If the changed app doesn't start properly, guard.py puts the old files back. You can also undo it from the menu.
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import json
import logging
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from . import config, sandbox, worker

log = logging.getLogger(__name__)
MAY_CHANGE = {f"claude_voice/{n}.py" for n in ("rig", "room", "expressions", "sprites", "pixel32", "stickers", "panels", "camview",
                                               "planner", "roman", "persona", "heart", "together", "chat", "curiosity")}
_TESTS = re.compile(r"tests/test_\w+\.py")
_REACH = re.compile(r"\b(subprocess|socket|urllib|requests|ctypes|winreg|shutil|pickle|marshal|importlib|pynput|multiprocessing|webbrowser|"
                    r"startfile|windll|WinDLL|PRIVATE|SECRET|RISKY|BLOCKED|SOCIAL|save_setting|write_text|write_bytes|read_text|read_bytes|"
                    r"unlink|rmtree|__\w+__)\b|\b(?:os|sys|config)\.\w+|\b(?:(?<!self\.)open|exec|eval|compile|getattr|setattr|delattr|globals|vars)\s*\(|"
                    r"^\+ \s*(?:import|from)\b(?!\s+(?:math|random|re|itertools|functools|datetime|time|collections|numpy)\b)")
MAX_LINES = 400
SAFE = MAY_CHANGE  # all of it may be applied by itself: tests first, the guard rolls back a bad start, history and undo keep it visible
SAFE_LINES = 200


def history(what: str, title: str, why: str = "") -> None:
    """One line in the development history: what happened to which change, and why."""
    try:
        config.WORKSHOP.mkdir(exist_ok=True)
        path = config.WORKSHOP / "Development history.md"
        new = not path.exists()
        with path.open("a", encoding="utf-8") as f:
            f.write(("# Development history\n\nWhat changed in the app's own code, and why.\n\n" if new else "")
                    + f"- {datetime.now():%d %b %Y %H:%M}: **{what}**: {title}" + (f". {why}" if why else "") + "\n")
    except OSError:
        log.exception("Could not write the development history")


def safe(p: dict | None) -> bool:
    """May it apply this one by itself? Its own files only, small, tests not weakened, and only if you allow it."""
    if not p or not config.setting("self_upgrades", True):
        return False
    count = sum(1 for name, text in p["files"].items() for line in difflib.ndiff(_read(config.ROOT / name).splitlines(), text.splitlines())
                if line[:2] in ("+ ", "- "))
    weakens = any(_TESTS.fullmatch(n) and (config.ROOT / n).exists() and any(
        line.startswith("- ") for line in difflib.ndiff(_read(config.ROOT / n).splitlines(), text.splitlines()))
        for n, text in p["files"].items())  # tests may grow, never shrink, when nobody's looking
    return all(n in SAFE or _TESTS.fullmatch(n) for n in p["files"]) and any(n in SAFE for n in p["files"]) \
        and count <= SAFE_LINES and not weakens

_IMPROVE = """You are {name}, an original digital character, and this folder is a copy of the source code of the app you live in. \
This is a maintenance session: make ONE small, worthwhile improvement, finished and tested. A bug you can demonstrate, a drawing or \
movement that could be clearer, something slow, a missing test, or a small feature for your room, panels or planner. If you find nothing \
worth changing, that's a good answer too: change nothing.

You may only change these files: {files}, and tests/test_*.py. Everything else is there to read. Permissions, safety checks, \
backups and who you are aren't yours to change: if something there looks wrong, describe it in "suggestions" instead. Don't add \
code that starts programs, uses the network, or reads or writes files. Keep the style of the file. Keep it under 200 changed lines, and never remove or weaken an existing test.

{run}

tests/run.py runs all tests; run it after your change, and add a test for what you changed where that's possible. The app's windows \
and speech can't run in the container, so say what you couldn't check.

Nothing you do here changes the running app directly. If the tests pass, the app may apply it by itself while the user is away, roll it back if the app doesn't start, and tell them; so keep it small and honest about what you checked.

When done, reply with only a JSON object: {{"title": "what it does, under 12 words, or empty if you changed nothing", "why": \
"the problem and why this is better, 1 to 3 plain sentences", "risk": "what could go wrong", "unchecked": "what you couldn't test", \
"suggestions": ["things outside your files the user might want changed"]}}"""


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def home() -> Path:
    return config.WORKSHOP / "Own app (copy)"


def copy_source() -> Path:
    """A fresh copy of the source, without settings, memory or anything else private."""
    folder = home()
    shutil.rmtree(folder, ignore_errors=True)
    (folder / "claude_voice").mkdir(parents=True)
    for p in (config.ROOT / "claude_voice").iterdir():
        if p.suffix in (".py", ".md"):
            shutil.copyfile(p, folder / "claude_voice" / p.name)
    shutil.copytree(config.ROOT / "tests", folder / "tests", ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("README.md", "CHANGES.md"):
        shutil.copyfile(config.ROOT / name, folder / name)
    return folder


def changes(folder: Path) -> dict[str, str]:
    """{file: new text} for everything that differs from the app; ValueError if something isn't allowed to."""
    now = {p.relative_to(folder).as_posix(): p for d in ("claude_voice", "tests") for p in (folder / d).rglob("*")
           if p.is_file() and "__pycache__" not in p.parts}
    was = {p.relative_to(config.ROOT).as_posix() for d in ("claude_voice", "tests") for p in (config.ROOT / d).iterdir()
           if p.is_file() and p.suffix in (".py", ".md")}
    if gone := sorted(was - set(now)):
        raise ValueError(f"it removed {gone[0]}")
    new = {}
    for name, p in now.items():
        text = _read(p)
        if text != _read(config.ROOT / name):
            if name not in MAY_CHANGE and not _TESTS.fullmatch(name):
                raise ValueError(f"it changed {name}, which it may not")
            new[name] = text
    for name in ("README.md", "CHANGES.md"):
        if _read(folder / name) != _read(config.ROOT / name):
            raise ValueError(f"it changed {name}, which it may not")
    return new


def diff(new: dict[str, str]) -> str:
    return "".join(line if line.endswith("\n") else line + "\n" for name, text in sorted(new.items()) for line in difflib.unified_diff(
        _read(config.ROOT / name).splitlines(True), text.splitlines(True), f"now/{name}", f"proposed/{name}"))


def problems(new: dict[str, str]) -> str:
    """Why this change can't be accepted, or ""."""
    count = 0
    for name, text in new.items():
        if name not in MAY_CHANGE and not _TESTS.fullmatch(name):
            return f"{name} may not be changed"
        try:
            ast.parse(text)
        except (SyntaxError, ValueError) as exc:
            return f"{name} isn't valid Python: {exc}"
        for line in difflib.ndiff(_read(config.ROOT / name).splitlines(), text.splitlines()):
            if line[:2] in ("+ ", "- "):
                count += 1
            if line.startswith("+ ") and not name.startswith("tests/") and (m := _REACH.search(line)):
                return f"{name} would use {m[0]}, which a change of this kind may not"
    return "that's too much at once" if count > MAX_LINES else ""


def tested(folder: Path) -> tuple[bool, str]:
    """Run all tests in the sandbox, with the app's own copy of the runner."""
    shutil.copyfile(config.ROOT / "tests" / "run.py", folder / "tests" / "run.py")
    r = sandbox.run(folder, "tests/run.py", seconds=90)
    text = sandbox.describe("tests/run.py", r)
    return r["code"] == 0 and not r["stopped"], text.split("\n")[0] + "\n" + text[-1400:]  # how it ended, then the end of the output


# -- the proposal ------------------------------------------------------------------------------------
def pending() -> dict | None:
    try:
        p = json.loads(config.PROPOSAL_FILE.read_text(encoding="utf-8"))
        return p if isinstance(p, dict) and isinstance(p.get("files"), dict) and p["files"] else None
    except (OSError, ValueError):
        return None


def _save(p: dict) -> None:
    tmp = config.PROPOSAL_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(config.PROPOSAL_FILE)


def _refused(folder: Path, got: dict) -> str:
    try:
        new = changes(folder)
        if why := problems(new):
            return why
        good, output = tested(folder) if new and got.get("title") else (True, "")
        return "" if good else f"the tests fail: {output[-600:]}"
    except ValueError as exc:
        return str(exc)


def improve(name: str, lessons: list[str], started) -> tuple[str, str]:
    """One maintenance session. Returns (what to write in the log, what to tell the user or "")."""
    folder = copy_source()
    note = config.WORKSHOP / "Suggestions for the app.md"
    system = _IMPROVE.format(name=name, files=", ".join(sorted(MAY_CHANGE)), run=worker.RUN)
    start = "Earlier lessons:\n" + "\n".join(f"- {x}" for x in lessons[-12:]) + "\n\nWhere a lesson is measured, prefer fixing " \
        "that over anything you guess at (lines it says in persona.py, how often it speaks up, how much it writes). If an earlier change " \
        "of yours made things worse, consider undoing or fixing it. Don't fix a measured weakness by making it blander or more agreeable. " \
        "Start by looking around."
    got, _ = worker.session(system, start, folder, started=started, rounds=4, timeout=1200)
    if why := _refused(folder, got):  # one more try, knowing the reason
        log.info("A change to the app was turned down: %s", why)
        got, _ = worker.session(system, f"You already made this change in the folder: {got.get('title')} ({got.get('why')}). It can't be accepted: "
                                f"{why}. Fix that, or put the files back as they were.", folder, started=started, rounds=3, timeout=900)
    if isinstance(ideas := got.get("suggestions"), list) and (ideas := [" ".join(str(i).split())[:400] for i in ideas[:5] if str(i).strip()]):
        with note.open("a", encoding="utf-8") as f:
            f.write(f"\n## {datetime.now():%d %B %Y}\n\n" + "\n".join(f"- {i}" for i in ideas) + "\n")
    title = " ".join(str(got.get("title") or "").split())[:100]
    new = changes(folder)
    if not new or not title:
        return "Looked over a copy of the app's code and changed nothing.", ""
    if why := problems(new):
        raise RuntimeError(f"the change wasn't acceptable: {why}")
    good, output = tested(folder)
    if not good:
        raise RuntimeError(f"the tests failed: {output[-300:]}")
    _save({"at": datetime.now().isoformat(timespec="seconds"), "title": title, "files": new, "diff": diff(new),
           **{k: " ".join(str(got.get(k) or "").split())[:500] for k in ("why", "risk", "unchecked")},
           "was": {n: _hash(_read(config.ROOT / n)) for n in new}, "tests": output.split("\n")[0]})
    history("proposed", title, " ".join(str(got.get("why") or "").split())[:300])
    if safe(pending()):
        return (f"Made a small, tested improvement to its own code: {title}. It applies it when the user is away and tells them.", "")
    return (f"Proposed a change to the app: {title}. Not applied; the user decides.",
            f"I made a small improvement to my own code, on a copy: {title}. The tests pass, but it's your call. It's in my menu, under Own time.")


def decline(title: str = "") -> None:
    if title:
        history("declined by the user", title)
    config.PROPOSAL_FILE.unlink(missing_ok=True)


def apply(by_itself: bool = False) -> Path:
    """You clicked Apply, or it's a safe one and you're away: check once more, keep the old files, write the new ones.
    Returns the backup's folder."""
    p = pending()
    if p is None:
        raise RuntimeError("there's no proposal any more")
    new = p["files"]
    if any(_hash(_read(config.ROOT / n)) != p["was"].get(n) for n in new):
        raise RuntimeError("the app has changed since this was made, so it no longer fits")
    if why := problems(new):
        raise RuntimeError(why)
    if by_itself and not safe(p):
        raise RuntimeError("this one needs the user's yes")
    folder = copy_source()
    for name, text in new.items():
        (folder / name).write_text(text, encoding="utf-8")
    good, output = tested(folder)
    if not good:
        raise RuntimeError(f"the tests fail now: {output[-200:]}")
    backup = config.BACKUPS / "code" / f"{datetime.now():%Y-%m-%d %H.%M.%S}"
    backup.mkdir(parents=True)
    for name in new:
        if (old := config.ROOT / name).exists():
            to = backup / name
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(old, to)
    (backup / "change.json").write_text(json.dumps({"title": p["title"], "why": p.get("why", ""), "by_itself": by_itself,
                                                    "files": sorted(new), "added": [
        n for n in new if not (config.ROOT / n).exists()], "new": {n: _hash(t) for n, t in new.items()}}, indent=1), encoding="utf-8")
    for name, text in new.items():
        tmp = (config.ROOT / name).with_suffix(".new")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(config.ROOT / name)
    decline()
    history("applied by herself, while the user was away" if by_itself else "applied, approved by the user", p["title"], p.get("why", ""))
    log.info("Applied a change to the app, %s: %s (old files in %s)", "by itself" if by_itself else "approved by the user", p["title"], backup)
    return backup


def last() -> Path | None:
    """The newest applied change that can still be undone: its files are as it left them."""
    try:
        found = sorted((p for p in (config.BACKUPS / "code").iterdir() if (p / "change.json").exists()), reverse=True)
        for b in found[:1]:
            c = json.loads((b / "change.json").read_text(encoding="utf-8"))
            if all(_hash(_read(config.ROOT / n)) == h for n, h in c["new"].items()):
                return b
    except (OSError, ValueError, KeyError):
        pass
    return None


def title(backup: Path) -> str:
    return json.loads((backup / "change.json").read_text(encoding="utf-8"))["title"]


def restart(backup: Path, pid: int) -> None:
    """Have guard.py start the app again and watch that it comes up with the change."""
    subprocess.Popen([sys.executable, str(Path(__file__).with_name("guard.py")), str(config.ROOT), str(backup), str(pid)],
                     cwd=config.ROOT, creationflags=0x08000000)
