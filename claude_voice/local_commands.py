"""Everyday voice commands handled on the PC itself: no Claude call, no tokens, instant.

LocalCommands.handle(text) returns what to say if it handled the request, or None to
pass it to Claude. Covers: opening and closing apps, sites and files, finding files,
web/YouTube/Spotify searches, volume and media keys, windows, lock, screenshots,
time/date/battery, clicking text on screen, WhatsApp messages and saved contacts,
today's activity, and a few mascot tricks.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import logging
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.parse import quote, quote_plus

from pynput.keyboard import Key
from pynput.mouse import Button, Controller as Mouse

from .roman import romanize
from . import persona
from .screen import ScreenWatcher, process_name, save_screenshot, window_title

log = logging.getLogger(__name__)
user32 = ctypes.windll.user32
user32.GetForegroundWindow.restype = wt.HWND

_SITES = {
    "youtube": "https://www.youtube.com", "google": "https://www.google.com", "gmail": "https://mail.google.com",
    "netflix": "https://www.netflix.com", "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai",
    "github": "https://github.com", "instagram": "https://www.instagram.com", "facebook": "https://www.facebook.com",
    "twitter": "https://x.com", "x": "https://x.com", "reddit": "https://www.reddit.com",
    "amazon": "https://www.amazon.in", "flipkart": "https://www.flipkart.com", "hotstar": "https://www.hotstar.com",
    "prime video": "https://www.primevideo.com", "maps": "https://maps.google.com", "google maps": "https://maps.google.com",
    "translate": "https://translate.google.com", "linkedin": "https://www.linkedin.com", "wikipedia": "https://www.wikipedia.org",
    "anilist": "https://anilist.co", "whatsapp web": "https://web.whatsapp.com", "drive": "https://drive.google.com",
    "google drive": "https://drive.google.com", "youtube music": "https://music.youtube.com",
}
_APP_PROCS = {  # spoken name -> process names, for closing
    "chrome": ["chrome"], "google chrome": ["chrome"], "edge": ["msedge"], "microsoft edge": ["msedge"],
    "browser": ["chrome", "msedge", "firefox", "brave", "opera"], "firefox": ["firefox"], "brave": ["brave"],
    "vs code": ["code"], "vscode": ["code"], "visual studio code": ["code"], "code": ["code"],
    "file explorer": ["explorer"], "explorer": ["explorer"], "files": ["explorer"], "folder": ["explorer"],
    "terminal": ["windowsterminal"], "notepad": ["notepad"], "spotify": ["spotify"], "whatsapp": ["whatsapp", "whatsapp.root"],
    "discord": ["discord"], "telegram": ["telegram"], "word": ["winword"], "excel": ["excel"],
    "powerpoint": ["powerpnt"], "calculator": ["calculatorapp"], "settings": ["systemsettings"],
    "vlc": ["vlc"], "steam": ["steam"], "paint": ["mspaint"], "teams": ["ms-teams"], "obs": ["obs64"],
}
_SEARCH_DIRS = ["Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"]
_SKIP_DIRS = {"node_modules", ".git", ".venv", "venv", "__pycache__", "appdata", "$recycle.bin", ".cache", "site-packages"}
_NUM_WORDS = {"zero": "0", "oh": "0", "o": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
              "six": "6", "seven": "7", "eight": "8", "nine": "9"}
_FILLER = re.compile(r"^(?:(?:please|pls|plz|can you|could you|would you|will you|kindly|hey|just|now|and|so|ok|okay|bro|yaar|dude|i want you to|i need you to|go ahead and|quickly)\s+)+", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|pls|for me|now|right now|real quick|thanks|thank you|na|yaar|bro|quickly|fast))+$", re.I)
_WORD_NUM = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
             "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
             "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
             "full": 100, "max": 100, "maximum": 100, "half": 50}
VISION = re.compile(r"\bwhat(?:'s| is| am i)\b.*\b(?:on (?:my |the )?screen|looking at|watching|this (?:video|image|picture|page|window))\b"
                    r"|\b(?:look at|see|describe|check out) (?:my |the |this )?(?:screen|window|page|image|picture|video)\b"
                    r"|\bwhat do you see\b|\bcan you see\b", re.I)
READS = re.compile(r"\b(?:summari[sz]e|explain|translate|read)\b.*\b(?:this|the (?:screen|page|window|text|article|error|message)|it)\b"
                   r"|\bwhat does (?:this|it) (?:say|mean)\b", re.I)


class LocalCommands:
    def __init__(self, actions, screen: ScreenWatcher, confirm: Callable[[str], bool],
                 contacts_file: Path, country_code: str, mascot: Callable[[str], None]) -> None:
        self.actions = actions  # Actions: reuses its app launcher and keyboard
        self.kb = actions.keyboard
        self.mouse = Mouse()
        self.screen = screen
        self.confirm = confirm
        self.contacts_file = contacts_file
        self.cc = country_code
        self.mascot = mascot
        self.desk = None  # her desk mascot actions (app.desk_action), set by the app when it's linked
        self.desk_busy = lambda: ""
        self.rules: list[tuple[re.Pattern, Callable[[re.Match], str | None]]] = [
            (r"^(?:what(?:'s| is) )?(?:the )?time(?: is it)?(?: (?:now|right now))?$|^what time is it", self._time),
            (r"^(?:what(?:'s| is) )?(?:the |today'?s )?(?:date|day)(?: today| is it| is today)?$|^what day is (?:it|today)", self._date),
            (r"\bbattery\b|\bhow much charge\b", self._battery),
            (r"^(?:what can you do|help|what are your commands)$", self._help),
            (r"^(?:take|grab) (?:a )?screen ?shot$|^screen ?shot$", self._screenshot),
            (r"^lock (?:my |the )?(?:pc|computer|laptop|screen|windows)$", self._lock),
            (r"^(?:show (?:the |my )?desktop|minimi[sz]e (?:everything|all(?: windows)?))$", lambda m: self._keys("win+d", "")),
            (r"^minimi[sz]e(?: (?:this|the|it|current))?(?: window| app)?$", lambda m: self._keys("win+down", "")),
            (r"^maximi[sz]e(?: (?:this|the|it|current))?(?: window| app)?$|^(?:make (?:it|this) )?full ?screen$",
             lambda m: self._keys("win+up", "")),
            (r"^(?:switch|change) (?:the )?(?:window|app|tab)s?$|^alt tab$", lambda m: self._keys("alt+tab", "")),
            (r"^(?:next|switch to the next) tab$", lambda m: self._keys("ctrl+tab", "")),
            (r"^(?:new tab|open a new tab)$", lambda m: self._keys("ctrl+t", "")),
            (r"^(?:close|exit|quit|kill|shut)(?: down)? (?P<x>.+)$", self._close),
            (r"^(?:(?:turn|crank) (?:the )?volume (?P<d>up|down)|volume (?P<d2>up|down)|(?P<d3>louder|quieter|softer))"
             r"(?: by (?P<n>\d+))?$", self._volume_step),
            (r"^(?:set|change|turn|put|make) (?:the )?volume (?:to |at )?(?P<n>\d+|[a-z]+(?:[ -][a-z]+)?)(?: ?percent| ?%)?$|^volume (?:at |to )?(?P<n2>\d+|[a-z]+(?:[ -][a-z]+)?)(?: ?percent| ?%)?$", self._volume_set),
            (r"^(?:un)?mute(?: (?:the )?(?:sound|volume|audio|pc|computer|it))?$", lambda m: self._keys("volumemute", "")),
            (r"^(?:go|hop|jump|move|walk)(?: over| across)? (?:in)?to (?:the |my )?(?:desk ?mascot|desk ?buddy|robot|little screens?|two screens)$"
             r"|^visit (?:the |my )?(?:desk ?mascot|desk ?buddy|robot)$", lambda m: self._mascot("desk", "Off I go!")),
            (r"^play (?P<q>.+?) on (?:the |my )?(?:desk ?mascot|desk ?buddy|robot|little screens?|two screens)$", self._desk_video),
            (r"^close (?:the )?(?:tab|page)(?: on (?:the |my )?(?:desk ?mascot|desk ?buddy|robot|little screens?))?$",
             lambda m: self._desk_op("close", "tab")),
            (r"^(?:put|move|open) (?:the |that |this )?(?:tab|page|it) on(?:to)? my (?:screen|pc|laptop|computer)$",
             lambda m: self._desk_op("screen", "tab")),
            (r"^stop (?:the )?(?:video|it|playing)(?: on (?:the |my )?(?:desk ?mascot|desk ?buddy|robot|little screens?))?$",
             self._desk_stop),
            (r"^(?:pause|stop|resume|play)(?: (?:the )?(?:music|song|video|it|this|playback))?$",
             lambda m: self._keys("playpause", "")),
            (r"^(?:next|skip)(?: (?:the )?(?:song|track|video|this|one))?$|^skip (?:this )?(?:song|track)$",
             lambda m: self._keys("nexttrack", "")),
            (r"^(?:previous|last|go back a)(?: song| track| video)$|^play the previous (?:song|track)$",
             lambda m: self._keys("prevtrack", "")),
            (r"^(?:search|look up|google)(?: on)?(?: google)?(?: for)? (?P<q>.+?)(?: on google| online| on the (?:web|internet))?$"
             r"(?<!youtube)(?<!spotify)", self._web_search_or_files),
            (r"^(?:search|look up)(?: on)? youtube(?: for)? (?P<q>.+)$|^(?:search|look up|find) (?P<q2>.+?) on youtube$"
             r"|^youtube (?P<q3>.+)$", self._youtube),
            (r"^play (?P<q>.+?) on youtube$", self._youtube),
            (r"^play (?P<q>.+?) on spotify$|^(?:search )?spotify (?:for )?(?P<q2>.+)$", self._spotify),
            (r"^(?:find|look for|locate|where(?:'s| is| are)|search (?:my (?:pc|computer|laptop|files) )?for)"
             r" (?:my |the |a |that )?(?P<q>.+?)(?: files?| folders?| documents?)?(?: on (?:my|this) (?:pc|computer|laptop))?$",
             self._find_files),
            (r"^(?:click|press|tap)(?: on)? (?:the )?(?P<x>.+?)(?: button| link| tab)?$", self._click),
            (r"^(?:save|add|remember)(?: (?:the )?(?:contact|number))? (?P<name>[a-z' ]+?)(?:'s|s)? (?:phone )?(?:number|contact)"
             r"(?: as| is|:)? (?P<num>[\d\s+\-()]+|(?:(?:zero|oh|o|one|two|three|four|five|six|seven|eight|nine|double \w+)[\s,-]*)+)$",
             self._save_contact),
            (r"^(?:text|message|whatsapp|send|write)(?: (?:a|an))?(?: (?:whatsapp|text|message|msg))*(?: to)? (?P<rest>.+)$",
             self._text),
            (r"^what (?:did|have) i (?:do|done|watch|watched|use|used|been doing)(?: today)?$"
             r"|^how (?:long|much time) (?:have i|did i) (?:spent?|been)", lambda m: self.screen.summary_today()),
            (r"^(?:do a )?dance$|^dance for me$", lambda m: self._mascot("dance", "Watch this!")),
            (r"^(?:come here|come back|over here)$", lambda m: self._mascot("come", "Coming!")),
            (r"^(?:go to sleep|take a nap|sleep)$", lambda m: self._mascot("sleep", "Okay, nap time.")),
            (r"^(?:open|launch|start|run|bring up)(?: up)? (?:the |my )?(?P<x>.+?)(?: app| application| website| site| program)?$",
             self._open),
        ]
        self.rules = [(re.compile(p, re.I), f) for p, f in self.rules]

    # -- entry -----------------------------------------------------------------
    def handle(self, text: str) -> str | None:
        self._orig = _TAIL.sub("", _FILLER.sub("", text.strip().strip(" .!?,").replace("’", "'"))).strip(" .!?,")
        t = self._orig.lower()
        if " and then " in t or (re.search(r"\b(?:and|then)\b", t) and re.match(r"^(?:open|launch|start|close)\b", t)):
            return None  # multi-step requests go to Claude
        for rx, fn in self.rules:
            m = rx.search(t)
            if m:
                try:
                    reply = fn(m)
                except Exception:
                    log.exception("Local command failed: %s", t)
                    return None
                if reply is not None:
                    log.info("Local: %s -> %s", t, reply)
                    return reply
        return None

    # -- info ----------------------------------------------------------------------
    def _time(self, m) -> str:
        t = datetime.now().strftime("%I:%M %p").lstrip("0")
        if 1 <= datetime.now().hour < 5:
            return persona.line("time_late", f"It's {t}.", t=t)
        return f"It's {t}."

    def _date(self, m) -> str:
        return "Today is " + datetime.now().strftime("%A, %B ") + str(datetime.now().day) + "."

    def _battery(self, m) -> str:
        class SPS(ctypes.Structure):
            _fields_ = [("ac", ctypes.c_byte), ("flag", ctypes.c_byte), ("pct", ctypes.c_byte),
                        ("saver", ctypes.c_byte), ("life", wt.DWORD), ("full", wt.DWORD)]
        s = SPS()
        ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s))
        if s.pct < 0 or s.pct > 100:
            return "I can't find a battery on this PC."
        msg = f"Your battery is at {s.pct} percent"
        if s.ac == 1:
            msg += " and charging." if s.pct < 100 else " and plugged in."
        elif s.life != 0xFFFFFFFF:
            h, mins = divmod(s.life // 60, 60)
            msg += f", about {h} hours {mins} minutes left." if h else f", about {mins} minutes left."
        else:
            msg += "."
        if s.pct < 20 and s.ac != 1:
            msg += persona.extra("battery_low")
        return msg

    def _help(self, m) -> str:
        return ("I can open and close apps and sites, find files, search the web or YouTube, control volume and music, "
                "take screenshots, lock the PC, click things on screen, send WhatsApp messages, "
                "look at your screen, and answer questions.")

    # -- windows, keys, system ------------------------------------------------------------
    def _keys(self, combo: str, say: str) -> str:
        self.actions._hotkey(combo)
        return say

    def _screenshot(self, m) -> str:
        path = save_screenshot()
        return f"Saved a screenshot to your Screenshots folder."

    def _lock(self, m) -> str:
        user32.LockWorkStation()
        return ""

    def _volume_step(self, m) -> str:
        up = (m.group("d") or m.group("d2") or "") == "up" or m.group("d3") == "louder"
        steps = max(1, min(int(m.group("n") or 10) // 2, 50))
        key = Key.media_volume_up if up else Key.media_volume_down
        for _ in range(steps):
            self.kb.tap(key)
        return ""

    def _volume_set(self, m) -> str:
        n = max(0, min(_to_int(m.group("n") or m.group("n2")), 100))
        for _ in range(50):
            self.kb.tap(Key.media_volume_down)
        for _ in range(n // 2):
            self.kb.tap(Key.media_volume_up)
        return f"Volume at {n} percent."

    def _close(self, m) -> str | None:
        x = re.sub(r"^(?:the|my|this|that|current)\s+", "", m.group("x")).strip()
        x = re.sub(r"\s+(?:app|application|window|program)$", "", x)
        if x in ("this", "it", "window", "app", "this window", "current window", ""):
            return self._close_window(user32.GetForegroundWindow())
        if x in ("tab", "this tab", "current tab"):
            return self._keys("ctrl+w", "")
        if x in ("all tabs",) or re.fullmatch(r"(?:the )?(?:pc|computer|laptop|system|windows|everything)", x):
            return None  # shutting down etc. goes through Claude and needs a spoken yes
        procs = _APP_PROCS.get(x, [x.replace(" ", "")])
        closed = 0
        for hwnd in _top_windows():
            app, title = process_name(hwnd), window_title(hwnd).lower()
            if app == "explorer" and _class(hwnd) != "CabinetWClass":
                continue  # never close the taskbar/desktop
            if app in procs or (len(x) > 3 and x in title and app not in ("python", "pythonw")):
                user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE: the app can still ask to save
                closed += 1
        if not closed:
            return f"I don't see {x} open."
        return persona.line("close", f"Closed {x}.", x=x) if closed == 1 else f"Closed {closed} {x} windows."

    def _close_window(self, hwnd) -> str:
        if not hwnd or _class(hwnd) in ("Shell_TrayWnd", "Progman", "WorkerW"):
            return "There's no window to close."
        user32.PostMessageW(hwnd, 0x0010, 0, 0)
        return ""

    # -- opening and searching ---------------------------------------------------------------
    def _open(self, m) -> str | None:
        x = m.group("x").strip()
        if x in _SITES:
            os.startfile(_SITES[x])
            return f"Opening {x}."
        if re.fullmatch(r"[\w.-]+\.(com|org|net|in|io|ai|co|dev|app|gg|tv)(/\S*)?", x):
            os.startfile("https://" + x)
            return f"Opening {x}."
        if re.search(r"\b(folder|downloads|documents|desktop|pictures|videos|music)\b", x):
            name = re.sub(r"\s*folder$", "", x).strip()
            for d in _SEARCH_DIRS:
                if name == d.lower():
                    os.startfile(str(Path.home() / d))
                    return f"Opening {d}."
        result = self.actions._open(x)
        if result.startswith("opened"):
            return persona.line("open", f"Opening {x}.", x=x)
        guess = _close_app_name(x)  # misheard? ("crome" -> chrome)
        if guess:
            if guess in _SITES:
                os.startfile(_SITES[guess])
                return f"Opening {guess}."
            if self.actions._open(guess).startswith("opened"):
                return f"Opening {guess}."
        hits = _search_files(x, limit=1)
        if hits:
            os.startfile(str(hits[0]))
            return f"Opening {hits[0].name}."
        return None  # let Claude figure it out

    def _web_search_or_files(self, m) -> str | None:
        q = m.group("q").strip()
        if re.search(r"\b(youtube|spotify)\b", q):
            return None
        if "file" in q or "folder" in q:
            return None
        os.startfile("https://www.google.com/search?q=" + quote_plus(q))
        return f"Searching for {q}."

    def _youtube(self, m) -> str:
        q = (m.group("q") or m.groupdict().get("q2") or m.groupdict().get("q3") or "").strip()
        os.startfile("https://www.youtube.com/results?search_query=" + quote_plus(q))
        return f"Here's {q} on YouTube."

    def _spotify(self, m) -> str:
        q = (m.group("q") or m.group("q2") or "").strip()
        os.startfile("spotify:search:" + quote(q))
        return f"Searching Spotify for {q}."

    def _find_files(self, m) -> str | None:
        q = m.group("q").strip()
        if q in ("it", "this", "that") or len(q) < 2:
            return None
        hits = _search_files(q, limit=5)
        if not hits:
            return f"I couldn't find anything called {q} in your folders. Say Juniper, google {q}, to search the web."
        subprocess.Popen(["explorer", "/select,", str(hits[0])])
        where = hits[0].parent.name
        more = f" I found {len(hits)} matches; showing the newest." if len(hits) > 1 else ""
        return persona.line("find", f"Found {hits[0].stem} in {where}.", where=where) + more

    def _click(self, m) -> str | None:
        x = m.group("x").strip()
        if x in ("it", "this", "that", "here"):
            self.mouse.click(Button.left)
            return ""
        pos = self.screen.find_text(x)
        if pos is None:
            return f"I can't see {x} on the screen."
        self.mouse.position = pos
        time.sleep(0.05)
        self.mouse.click(Button.left)
        return ""

    # -- messaging ---------------------------------------------------------------------------------
    def _contacts(self) -> dict[str, str]:
        try:
            return {k.lower(): v for k, v in json.loads(self.contacts_file.read_text(encoding="utf-8")).items()}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_contact(self, m) -> str:
        name = _clean_name(m.group("name"))
        digits = _digits(m.group("num"))
        if len(digits) < 8:
            return "I didn't catch the full number. Please say it again, digit by digit."
        if len(digits) == 10:
            digits = self.cc + digits
        contacts = self._contacts()
        contacts[name] = digits
        self.contacts_file.write_text(json.dumps(contacts, indent=2), encoding="utf-8")
        return f"Saved {name}'s number, ending in {' '.join(digits[-4:])}."

    def _text(self, m) -> str | None:
        rest = m.group("rest").strip()
        contacts = self._contacts()
        name = msg = None
        sep = re.search(r"(?: on whatsapp)?,? (?:saying|that says|that|to say|telling (?:them|him|her)(?: that)?)[:,]? |: | on whatsapp,? ", rest)
        if sep:
            name, msg = rest[:sep.start()], rest[sep.end():]
        else:  # "text mom I'm running late": the longest saved name the sentence starts with
            bare = re.sub(r"^my\s+", "", rest)
            for k in sorted(contacts, key=len, reverse=True):
                if bare.startswith(k + " "):
                    name, msg = k, bare[len(k) + 1:]
                    break
            if name is None:
                name, _, msg = bare.partition(" ")
        name, msg = _clean_name(name), (msg or "").strip(" ,:")
        if name in ("me", "myself", "you", "") or not msg:
            return None
        start = self._orig.lower().rfind(msg)  # keep the message's original capitals
        if start != -1:
            msg = self._orig[start:start + len(msg)]
        number = contacts.get(name) or next((v for k, v in contacts.items() if k.split()[0] == name.split()[0]), None)
        if not number:
            return (f"I don't have {name}'s number yet. Say: Juniper, save {name}'s number as, and then the number. "
                    f"You can also add people to contacts dot json in the Claude Voice folder.")
        # Drafts only: the message is typed into the chat and you press send yourself.
        os.startfile(f"whatsapp://send?phone={number}&text={quote(romanize(msg))}")
        return f"Typed it in your chat with {name.title()}. Check it and hit send when you're happy."

    def _desk_video(self, m) -> str | None:
        """A video file on the desk mascot's screens, found by name in Videos, Downloads, Desktop and the rest."""
        if self.desk is None:
            return None
        from .deskshow import VIDEO_TYPES

        q = m.group("q").strip()
        found = [p for p in _search_files(q, limit=20) if p.suffix.lower() in VIDEO_TYPES]
        if not found:
            return f"I couldn't find a video called {q}."
        return self.desk({"type": "desk", "op": "video", "path": str(found[0])})

    def _desk_op(self, op: str, needs: str) -> str | None:
        if self.desk is None or self.desk_busy() != needs:
            return None  # nothing of the desk mascot's: the usual meaning
        return self.desk({"type": "desk", "op": op})

    def _desk_stop(self, m) -> str | None:
        if self.desk is None or self.desk_busy() != "video":
            return None  # not the desk's: the ordinary media keys
        return self.desk({"type": "desk", "op": "stop"})

    def _mascot(self, trick: str, say: str) -> str:
        self.mascot(trick)
        return say


# -- helpers ------------------------------------------------------------------------------------------
def _to_int(spoken: str) -> int:
    """'40', 'forty', 'forty five', 'forty-five', 'full' -> int."""
    spoken = spoken.strip().lower()
    if spoken.isdigit():
        return int(spoken)
    total = 0
    for w in re.split(r"[\s-]+", spoken):
        if w not in _WORD_NUM:
            raise ValueError(spoken)
        total += _WORD_NUM[w]
    return total


_APP_NAMES: list[str] = []


def _close_app_name(name: str) -> str | None:
    """Best guess for a misheard app or site name, from the Start menu and known sites."""
    import difflib
    import glob

    if not _APP_NAMES:
        from .actions import _START_MENUS

        titles = {os.path.splitext(os.path.basename(p))[0].lower()
                  for root in _START_MENUS for p in glob.glob(os.path.join(root, "**", "*.lnk"), recursive=True)}
        _APP_NAMES.extend(sorted(t for t in titles if "uninstall" not in t) + list(_SITES) + list(_APP_PROCS))
    hit = difflib.get_close_matches(name.lower(), _APP_NAMES, n=1, cutoff=0.75)
    return hit[0] if hit else None


def _clean_name(name: str) -> str:
    return re.sub(r"^(?:my|to)\s+", "", name.strip().lower()).strip(" '")


def _digits(spoken: str) -> str:
    words = re.split(r"[\s,\-]+", spoken.lower())
    out, i = [], 0
    while i < len(words):
        w = words[i]
        if w in ("double", "triple") and i + 1 < len(words):
            d = _NUM_WORDS.get(words[i + 1], words[i + 1] if words[i + 1].isdigit() else "")
            out.append(d * (2 if w == "double" else 3))
            i += 2
            continue
        out.append(_NUM_WORDS.get(w, re.sub(r"\D", "", w)))
        i += 1
    return "".join(out)


def _class(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, buf, 128)
    return buf.value


def _top_windows() -> list:
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0 and not user32.GetWindow(hwnd, 4):
            found.append(hwnd)
        return True

    user32.EnumWindows(cb, 0)
    return found


def _search_files(query: str, limit: int = 5, budget: float = 4.0) -> list[Path]:
    """Files/folders in your personal folders whose names contain every word of query, newest first."""
    words = [w for w in re.split(r"[\s_\-.]+", query.lower()) if w and w not in ("the", "my", "a", "file", "folder")]
    if not words:
        return []
    home = Path.home()
    roots = [home / d for d in _SEARCH_DIRS] + [p for p in home.glob("OneDrive*") if p.is_dir()]
    hits: list[tuple[float, int, Path]] = []
    deadline = time.monotonic() + budget
    for root in roots:
        if not root.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            if time.monotonic() > deadline:
                break
            depth = len(Path(dirpath).relative_to(root).parts)
            dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_DIRS and not d.startswith(".") and depth < 6]
            for name in dirnames + filenames:
                low = name.lower()
                if all(w in low for w in words):
                    p = Path(dirpath) / name
                    try:
                        mtime = p.stat().st_mtime
                    except OSError:
                        continue
                    exact = 0 if Path(low).stem == " ".join(words) else 1
                    hits.append((exact, -mtime, p))
    hits.sort()
    return [p for _, _, p in hits[:limit]]
