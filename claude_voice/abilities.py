"""What the companion can do, in one list: what each thing is for, whether it works right now, its limits and who decides.

Three levels of permission:
  1  its own business: it does this without asking (reading the web, its notebook, its own projects)
  2  on your PC, because you asked or allowed it once (apps, commands, files in project folders you allowed)
  3  only after your yes, each time (deleting, overwriting, installing, closing programs, changing the app itself)
  -  not possible at all, whatever anybody says

This list describes the rules; it doesn't enforce them. That happens in actions.py (RISKY, BLOCKED, drafts only),
worker.py (folders), sandbox.py (running code), selfwork.py (changes to the app) and screen.py (private windows).
"""

from __future__ import annotations

import logging
import shutil
import time
from dataclasses import dataclass

from . import config, sandbox, usage

log = logging.getLogger(__name__)
LEVELS = {1: "by yourself", 2: "when the user asked for it or allowed it", 3: "only after the user's yes, each time",
          0: "not possible"}


@dataclass
class Ability:
    name: str
    purpose: str
    level: int
    limits: str = ""
    problem: str = ""  # why it doesn't work at the moment; "" = it works


_sandbox: tuple[float, str] = (-1e9, "")


def _no_sandbox() -> str:
    global _sandbox
    if time.monotonic() - _sandbox[0] > 600:
        _sandbox = (time.monotonic(), sandbox.works())
    return _sandbox[1]


def _off(on: bool, why: str) -> str:
    return "" if on else why


def everything(a) -> list[Ability]:
    """The list as it is at this moment; `a` is the Assistant."""
    claude = _off(bool(shutil.which("claude")), "Claude Code isn't installed")
    own = claude or _off(a.studio.enabled, "own time is switched off in the menu")
    left = max(0, a.studio.left())
    looked = a.identity.count_today("research") + a.identity.count_today("research (failed)")
    folders = a.desk.library.folders()
    allowed = config.setting("work_folders", []) or []
    return [
        Ability("own web exploration", "look into questions on your own list, compare sources, write it up, and go on where you left off", 1,
                "nothing about the user goes into it; no logins, forms or downloads", own),
        Ability("own projects", "stories, research, programs, pictures, collections: sessions in their own folder", 1,
                f"{left} own-time sessions left today, while the user is away from the keyboard", own),
        Ability("running Python", "test or use code you wrote, in own projects and project work", 1,
                "isolated copy: no network, no windows, 60 s, 768 MB; numpy, Pillow, python-pptx, python-docx and openpyxl", _no_sandbox()),
        Ability("pictures and slides", "draw pictures and make slides or spreadsheets with Python code", 1,
                "drawn by code; there is no image generator", _no_sandbox()),
        Ability("memory, notebook, room, feelings", "keep and change what's yours", 1, "no passwords, codes or account details"),
        Ability("research on request", "look a subject up properly and report back", 2,
                f"{max(0, config.RESEARCH_PER_DAY - looked)} left today; the topic may hold no names or private things", claude),
        Ability("reading documents", "find, show and discuss documents on panels", 2,
                f"searches {len(folders)} allowed folder{'' if len(folders) == 1 else 's'}; private documents are shown but not read", ""),
        Ability("project work", "write and change files in one project folder, test Python, report", 2,
                f"a folder of the user's needs their yes the first time ({len(allowed)} allowed now); it's copied before each job", claude),
        Ability("apps, mouse and keyboard, PowerShell", "operate the PC for a task", 2,
                "only for what the user asked; nothing runs as administrator by itself"),
        Ability("the user's browser", "open pages and click through them on request", 2, "no purchases or form submissions without the user"),
        Ability("seeing the screen", "know what's in front and read it", 2,
                "banking, payment and password windows are blacked out; protected video can't be seen"),
        Ability("hearing the PC's sound", "follow the video or song that's playing", 2, "a transcript, with mistakes",
                _off(a.hearing is not None, "switched off")),
        Ability("webcam hand gestures", "let the user work the mouse and some keys by hand; thumbs up/down answer you", 2, "you never see the picture",
                _off(a.gestures.enabled, "switched off")),
        Ability("creating, copying, moving, renaming and writing files", "routine steps of a task the user gave you", 2,
                "done without asking; an overwritten file is backed up first"),
        Ability("deleting into the Recycle Bin, closing programs politely, downloads, the user's own settings", "bigger steps, by your own judgement", 2,
                "no questions: you weigh each step; power and installing only when the user asked for it"),
        Ability("deleting for good, security, services, access rights, sending, running fetched code", "never yours to do", 3,
                "refused with a reason; you say what's in the way in a line, or take the safer route"),
        Ability("improving your own app", "make a tested change to your drawing, room, panels, planner, persona lines, moods, chat or curiosity code", 3,
                "works on a copy; tested changes under 200 lines you apply yourself while the user is away and tell them (backed up, "
                "rolled back if you don't start, undoable, in the development history; existing tests can't be weakened); bigger ones wait in the menu; "
                "permissions, safety code and who you are can't be changed this way, only suggested in words", claude or _no_sandbox()),
        Ability("messages, mail and posts", "type a draft into the box", 2, "you never send; the user does"),
        Ability("sending, posting, buying, publishing", "", 0),
        Ability("making pictures or video with AI, phone calls", "", 0),
        Ability("recognising people by face or voice", "", 0),
        Ability("changing your own permissions, copying yourself elsewhere, refusing to be closed", "", 0),
    ]


def prompt(a) -> str:
    out = ["\n\n# What you can do (checked just now; never claim anything that isn't here or doesn't work)"]
    for level, how in LEVELS.items():
        out.append(f"{how[0].upper()}{how[1:]}:")
        for x in everything(a):
            if x.level == level:
                out.append(f"- {x.name}" + (f": {x.purpose}" if x.purpose else "") + (f" ({x.limits})" if x.limits else "")
                           + (f" [NOT WORKING NOW: {x.problem}]" if x.problem else ""))
    return "\n".join(out)


def page(a) -> str:
    """The same list for you, as Markdown."""
    you = {1: "On her own", 2: "When you ask, or allowed it once", 3: "Only after your yes, each time", 0: "Not possible"}
    out = [f"# What Juniper can do\n\n*Checked {time.strftime('%d %B %Y, %H:%M')}*"]
    for level, title in you.items():
        out.append(f"## {title}\n")
        for x in everything(a):
            if x.level == level:
                limits = x.limits.replace("the user's", "your").replace("the user is", "you are").replace("the user", "you").replace("you wrote", "she wrote") \
                    .replace("you never", "she never")
                out.append(f"- **{x.name}**" + (f" ({limits})" if limits else "") + (f" - *not working now: {x.problem}*" if x.problem else ""))
        out.append("")
    out.append(f"## What she used of your Claude plan, by kind of call\n\n{usage.report()}\n")
    return "\n".join(out)
