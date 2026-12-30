"""Runs the actions Claude proposes. Routine and reversible steps just happen; destructive, security, install, download and
power steps need the user's yes (by voice, on the phone, or with the buttons in the written chat); some never run."""

from __future__ import annotations

import glob
import logging
import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from typing import Callable

import ctypes
from pathlib import Path

from pynput.keyboard import Controller as Keyboard, Key, KeyCode
from pynput.mouse import Button, Controller as Mouse
from .roman import romanize

user32 = ctypes.windll.user32
_BUTTONS = {"left": Button.left, "right": Button.right, "middle": Button.middle}

log = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Always ask first, whatever Claude says. Creating, copying, moving and renaming are reversible and aren't on it;
# overwriting a file with write_file keeps the old one in backups/files first.
RISKY = re.compile(
    r"(\b(remove-item|rm|del|erase|rmdir|rd|"
    r"set-content|out-file|clear-content|"
    r"stop-process|kill|taskkill|stop-service|restart-service|set-service|"
    r"stop-computer|restart-computer|shutdown|logoff|rundll32|"
    r"set-itemproperty|new-itemproperty|remove-itemproperty|reg|"
    r"set-executionpolicy|set-mppreference|netsh|net|sc|schtasks|"
    r"winget|choco|msiexec|uninstall|install-module|install-package|"
    r"invoke-expression|iex|invoke-webrequest|iwr|invoke-restmethod|irm|curl|wget|start-bitstransfer|"
    r"send-mailmessage|clear-recyclebin|takeown|icacls|attrib|"
    r"enable-\w+|disable-\w+|set-\w+|remove-\w+|clear-\w+|"
    r"start-process\s+[^;]*-verb\s+runas)\b|>{1,2}\s*(?!\$null))",
    re.I,
)
# Judgement instead of questions (judge()): what RISKY catches is either done a safer way or not done, with a reason
# Claude can act on. Nothing here asks the user.
_DELETE = re.compile(r"\b(remove-item|rm|del|erase|rmdir|rd)\b", re.I)
_OVERWRITE = re.compile(r"\b(set-content|out-file|clear-content)\b|(?<![0-9])>{1,2}\s*(?!\$null|&)", re.I)
_KILL = re.compile(r"\b(stop-process|kill|taskkill)\b", re.I)
_POWER = re.compile(r"\b(stop-computer|restart-computer|shutdown|logoff)\b", re.I)
_SOFTWARE = re.compile(r"\b(winget|choco|msiexec|uninstall|install-module|install-package)\b", re.I)
_NEVER = re.compile(  # security, access, sending, code fetched from elsewhere, emptying the bin: not hers to do
    r"\b(set-executionpolicy|set-mppreference|add-mppreference|netsh|net\s+(?:user|localgroup|share)|takeown|icacls|"
    r"\w+-netfirewall\w*|\w+-localuser|\w+-localgroup\w*|set-acl|\w+-bitlocker\w*|invoke-expression|iex|send-mailmessage|"
    r"clear-recyclebin|rundll32|stop-service|restart-service|set-service|new-service|sc|schtasks|\w+-scheduledtask|"
    r"remove-appxpackage|attrib)\b|-verb\s+runas|\bhklm:|hkey_local_machine|\breg(?:\.exe)?\s+(?:add|delete|import)", re.I)
_REGISTRY_USER = re.compile(r"\b(set-itemproperty|new-itemproperty|remove-itemproperty)\b", re.I)
_HARMLESS = re.compile(r"\b(set-location|set-clipboard|set-variable|set-alias|set-strictmode|clear-host|clear-variable|"
                       r"remove-variable|remove-job|remove-module)\b", re.I)
_ASKED_POWER = re.compile(r"\b(shut ?down|turn off|power off|restart|reboot|sign out|log ?off|log out)\b", re.I)
_ASKED_SOFTWARE = re.compile(r"\b(install|uninstall|remove|get rid of|update|upgrade)\b", re.I)
_SYSTEM_PROCS = {"csrss", "wininit", "winlogon", "lsass", "services", "svchost", "smss", "system", "dwm", "fontdrvhost",
                 "msmpeng", "securityhealthservice", "python", "pythonw", "claude"}


def judge(command: str, asked: str = "", risky: bool = False) -> str | None:
    """None: just run it. Otherwise why it wasn't run and what to do instead (goes back to Claude, which adapts or tells the user
    in a line). asked: the user's own request this time; power and software steps only run when they asked for that."""
    if _NEVER.search(command):
        return ("not run: security settings, services, access rights, sending, emptying the Recycle Bin and running code fetched "
                "from elsewhere aren't yours to do. Tell the user in one line what it would take, with the command if useful")
    if _DELETE.search(command):
        return 'not run: deleting for good can\'t be undone. Use {"type": "recycle", "path"} instead (Recycle Bin, restorable)'
    if _OVERWRITE.search(command):
        return 'not run: overwriting from PowerShell keeps no copy. Use {"type": "write_file"} instead (it backs up the old file)'
    if _KILL.search(command):
        return 'not run: killing a program loses unsaved work. Use {"type": "close", "name"} instead (closes it politely)'
    if _POWER.search(command) and not _ASKED_POWER.search(asked):
        return "not run: shutting down, restarting or signing out only when the user asks for it"
    if _SOFTWARE.search(command) and not _ASKED_SOFTWARE.search(asked):
        return "not run: installing or removing software only when the user asks for it"
    if _REGISTRY_USER.search(command) and not (asked and re.search(r"\bhkcu:|hkey_current_user", command, re.I)):
        return "not run: only the user's own settings (HKCU), and only when they asked for a setting"
    generic = re.findall(r"\b(?:set|enable|disable|remove|clear)-\w+", command, re.I)
    if any(not _HARMLESS.search(g) and not _REGISTRY_USER.search(g) and not _DELETE.search(g) and not _OVERWRITE.search(g)
           for g in generic) and not asked:
        return "not run: changing settings only for something the user asked for"
    if risky and not asked:
        return "not run: you judged it risky and the user didn't ask for it. Find a safer way, or leave it"
    return None


# Never run, even with a yes.
BLOCKED = re.compile(
    r"\bformat-volume\b|(?:^|[;&|({]\s*)format(?:\.com)?\s+[a-z]:|\bcipher(?:\.exe)?\s+/w|"
    r"\b(?:diskpart|bcdedit|vssadmin|clear-disk|initialize-disk|remove-partition|"
    r"reagentc|manage-bde|mbr2gpt)\b",
    re.I,
)

# Chat apps and social media: Claude may type drafts here but never send or post.
SOCIAL = re.compile(
    r"whatsapp|instagram|facebook|messenger|telegram|discord|signal|snapchat|linkedin|twitter|\bx\.com\b|"
    r"\bon x\b|/ x$|reddit|threads|slack|teams|skype|wechat|line\.exe|tiktok|youtube studio|gmail|outlook|"
    r"\bmail\b",
    re.I,
)
_EDIT_KEYS = {"backspace", "delete", "del", "left", "right", "up", "down", "home", "end", "ctrl+a", "ctrl+z",
              "ctrl+backspace", "shift+enter", "shift+home", "shift+end", "ctrl+left", "ctrl+right"}
SEND_WORDS = re.compile(r"\b(send|post|share|publish|reply|tweet|comment|submit|upload)\b", re.I)
# what she never presses on her own (unasked), whatever the app
OWN_REFUSE = re.compile(r"\b(send|post|share|publish|reply|tweet|comment|submit|upload|buy|pay|purchase|order|checkout|"
                        r"subscribe|join|donate|transfer|delete|remove|unsubscribe|confirm|install|uninstall|sign ?out|"
                        r"log ?out|block|report|follow|unfollow|like|accept|decline|allow|deny)\b", re.I)
_NEED_MOUSE = ("not done: that needs their real mouse and they're using it right now. Your own pointer can press "
               "buttons, links, tabs and boxes, scroll and fill fields; for the rest, ask them or wait until they're away")
_NEED_KEYS = ("not done: that needs their keyboard and they're using it right now. Give a window \"title\" to send single "
              "keys to it, or type into a field with x, y")
_MEDIA = {"playpause", "nexttrack", "prevtrack", "volumeup", "volumedown", "volumemute", "mute"}

_KEYS = {
    "ctrl": Key.ctrl, "control": Key.ctrl, "alt": Key.alt, "shift": Key.shift,
    "win": Key.cmd, "windows": Key.cmd, "cmd": Key.cmd, "enter": Key.enter, "return": Key.enter,
    "esc": Key.esc, "escape": Key.esc, "tab": Key.tab, "space": Key.space,
    "backspace": Key.backspace, "delete": Key.delete, "del": Key.delete,
    "up": Key.up, "down": Key.down, "left": Key.left, "right": Key.right,
    "home": Key.home, "end": Key.end, "pageup": Key.page_up, "pagedown": Key.page_down,
    "volumeup": Key.media_volume_up, "volumedown": Key.media_volume_down,
    "volumemute": Key.media_volume_mute, "mute": Key.media_volume_mute,
    "playpause": Key.media_play_pause, "nexttrack": Key.media_next,
    "prevtrack": Key.media_previous, "printscreen": Key.print_screen,
    **{f"f{i}": getattr(Key, f"f{i}") for i in range(1, 13)},
}
_START_MENUS = [
    os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs"),
    os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
]
_URI_APPS = {
    "settings": "ms-settings:", "calculator": "calculator:", "calc": "calculator:",
    "store": "ms-windows-store:", "camera": "microsoft.windows.camera:",
    "photos": "ms-photos:", "mail": "outlookmail:", "clock": "ms-clock:",
    "spotify": "spotify:", "whatsapp": "whatsapp:",
}

Confirm = Callable[[str], bool]


class Actions:
    present = own = drafted = False  # (see __init__)
    _mine, _last_hwnd = 0.0, 0

    def __init__(self, confirm: Confirm, set_gestures: Callable[[bool], str], screen=None) -> None:
        self.confirm = confirm
        self.set_gestures = set_gestures
        self.screen = screen  # ScreenWatcher, for clicking on text
        self.keyboard = Keyboard()
        self.mouse = Mouse()
        self.work = lambda task, folder, name: "project work isn't available here"  # set by the assistant
        self.documents = lambda a: "failed: documents aren't available here"  # set by the assistant
        self.own_project = lambda name: "failed: own projects aren't available here"  # set by the assistant
        self.ui = lambda a: "failed: the JuniperAI window isn't available here"  # set by the app: "app" and "perch"
        self.wants_look = False  # Claude asked to see the screen again after acting
        self.drafted = False  # typed into a chat/social window during this request
        self.present = False  # they're at the PC (her own doing): only her own pointer, never their mouse or keyboard
        self.own = False  # nobody asked: she never presses OWN_REFUSE things
        self.pointer = lambda x, y: None  # set by the app: shows where her pointer pressed
        self.desk_tab = None  # set by the app while the desk mascot is linked: web links open on its left screen
        self._mine = 0.0  # when she last used the real mouse or keyboard
        self._last_hwnd = 0  # the window her pointer last worked in

    def new_request(self, asked: str = "") -> None:
        """asked: the user's own words this time ("" for something it does on its own or overheard)."""
        self.drafted = False
        self.asked = asked
        self.present = self.own = False

    @staticmethod
    def in_social() -> bool:
        """Is a chat or social media window in front?"""
        from .screen import process_name, window_title

        hwnd = user32.GetForegroundWindow()
        return bool(SOCIAL.search(f"{process_name(hwnd)} {window_title(hwnd)}"))

    def type_draft(self, text: str) -> None:
        """Type text where Enter would send: new lines become Shift+Enter."""
        for i, line in enumerate(romanize(str(text)).replace("\r", "").split("\n")):
            if i:
                with self.keyboard.pressed(Key.shift):
                    self.keyboard.tap(Key.enter)
            self.keyboard.type(line)

    def _draft_guard(self, a: dict, kind: str) -> str | None:
        """Chats and social media: Claude drafts, the user sends. Returns a refusal or None."""
        if kind not in ("keys", "click", "double_click", "right_click", "click_text", "type", "powershell"):
            return None
        if not self.in_social():
            return None
        if kind == "click_text" and SEND_WORDS.search(str(a.get("text", ""))):
            return "blocked: in chats and social media you only draft; the user presses send"
        if kind == "keys" and self.drafted:
            keys = str(a.get("keys", "")).lower().replace(" ", "")
            # after typing a draft only editing keys are allowed (Enter, Tab+Space etc. could send it)
            if keys not in _EDIT_KEYS:
                return "blocked: with a draft typed, only editing keys are allowed; the user sends it themselves"
        if self.drafted and kind in ("click", "double_click", "right_click", "click_text"):
            return "blocked: a draft is typed; clicking now could send it, so the user takes it from here"
        return None

    def run_all(self, actions: list[dict]) -> list[str]:
        """Run each action; return one result line per action for Claude."""
        self.wants_look = False
        results = []
        for i, action in enumerate(actions, 1):
            if not isinstance(action, dict):
                continue
            try:
                outcome = self._run(action)
            except Exception as exc:
                log.exception("Action failed: %s", action)
                outcome = f"failed: {exc}"
            log.info("Action %s -> %s", action, outcome[:300])
            results.append(f"{i}. {action.get('type')}: {outcome}")
        return results

    def _theirs(self) -> bool:
        """Is someone else using the real mouse or keyboard right now (input in the last 1.5 s that wasn't hers)?"""
        if self.present:
            return True
        from .screen import idle_seconds

        idle = idle_seconds()
        return idle < 1.5 and abs((time.monotonic() - idle) - self._mine) > 0.5

    def _run(self, a: dict) -> str:
        kind = a.get("type")
        if (refusal := self._draft_guard(a, kind)) is not None:
            return refusal
        if self.present and kind in ("focus", "open", "close", "drag", "move", "gestures"):
            return f"not now: {kind} would take over their screen while they're using it"
        if kind == "type" and "x" not in a and self._theirs():
            return _NEED_KEYS
        if kind == "type" and self.in_social():
            self.type_draft(str(a.get("text", "")))
            self.drafted = True
            return "typed as a draft (not sent; the user reviews and sends it)"
        if kind == "open":
            return self._open(str(a.get("target", "")).strip())
        if kind == "powershell":
            return self._powershell(str(a.get("command", "")), bool(a.get("risky")), str(a.get("why", "")))
        if kind == "keys":
            return self._keys(a)
        if kind == "type":
            if "x" in a:
                return self._write(a)
            self._mine = time.monotonic()
            self.keyboard.type(romanize(str(a.get("text", ""))))
            self._mine = time.monotonic()
            return "typed"
        if kind == "wait":
            time.sleep(min(float(a.get("seconds", 1)), 10))
            return "waited"
        if kind == "gestures":
            return self.set_gestures(bool(a.get("on", True)))
        if kind in ("click", "double_click", "right_click", "move"):
            return self._click(a, kind)
        if kind == "drag":
            if self._theirs():
                return _NEED_MOUSE
            return self._drag(a)
        if kind == "scroll":
            return self._scroll(a)
        if kind == "click_text":
            return self._click_text(a)
        if kind == "look":
            self.wants_look = True
            return "a fresh screenshot is attached"
        if kind == "focus":
            return self._focus(str(a.get("title", "")))
        if kind == "read_file":
            return self._read_file(str(a.get("path", "")))
        if kind == "recycle":
            return self._recycle(str(a.get("path", "")))
        if kind == "close":
            return self._close(str(a.get("name", "")))
        if kind == "write_file":
            return self._write_file(str(a.get("path", "")), str(a.get("content", "")), bool(a.get("append")))
        if kind == "document":
            return self.documents(a)
        if kind == "research":
            return self.research(str(a.get("topic", "")))
        if kind == "own_project":
            return self.own_project(str(a.get("name") or ""))
        if kind in ("app", "perch", "desk"):
            return self.ui(a)
        if kind == "work":
            return self.work(str(a.get("task", "")), str(a.get("folder") or ""), str(a.get("name") or ""))
        return f"unknown action type {kind!r}"

    # -- mouse ---------------------------------------------------------------------------
    @staticmethod
    def _point(x, y) -> tuple[int, int]:
        """Screenshot pixels -> screen pixels."""
        from .screen import SHOT_SCALE, screen_size

        k = SHOT_SCALE[0]
        w, h = screen_size()
        return max(0, min(w - 1, round(float(x) * k))), max(0, min(h - 1, round(float(y) * k)))

    # her own pointer (hands.py): their mouse, cursor and keyboard focus stay theirs
    def _press(self, x: int, y: int) -> str | None:
        from . import hands
        from .screen import process_name, window_title

        hwnd = hands.window_at(x, y)
        social = bool(hwnd) and bool(SOCIAL.search(f"{process_name(hwnd)} {window_title(hwnd)}"))
        refuse = OWN_REFUSE if self.own else SEND_WORDS if social or self.drafted else None
        done = hands.press(x, y, refuse)
        if done and not done.startswith("blocked"):
            self._last_hwnd = hwnd
            self.pointer(x, y)
            return f"{done} with your own pointer (their mouse untouched)"
        return done

    def _write(self, a: dict) -> str:
        from . import hands
        from .screen import process_name, window_title

        x, y = self._point(a.get("x", 0), a.get("y", 0))
        done = hands.write(x, y, romanize(str(a.get("text", ""))))
        if done:
            hwnd = self._last_hwnd = hands.window_at(x, y)
            self.drafted = self.drafted or bool(hwnd and SOCIAL.search(f"{process_name(hwnd)} {window_title(hwnd)}"))
            self.pointer(x, y)
            return f"{done} with your own pointer (nothing sent)"
        return "failed: that isn't a field your own pointer can write into; click it and type, when they're not typing"

    def _keys(self, a: dict) -> str:
        combo = str(a.get("keys", ""))
        bare = combo.lower().replace(" ", "")
        if bare in _MEDIA:  # media keys go to whatever's playing, not to a window: they take nothing from anyone
            return self._hotkey(combo)
        title = str(a.get("title") or "").strip()
        if title or self._theirs():
            from . import hands

            hwnd = self._window(title) if title else self._last_hwnd
            if not hwnd:
                return f"no open window with {title!r} in its title" if title else _NEED_KEYS
            done = hands.keys(hwnd, combo)
            return done or "not done: only single keys (no ctrl/alt/win) can be sent to a window without their keyboard"
        self._mine = time.monotonic()
        try:
            return self._hotkey(combo)
        finally:
            self._mine = time.monotonic()

    @staticmethod
    def _window(title: str) -> int:
        want, found = title.lower(), []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def each(hwnd, _):
            if user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
                buf = ctypes.create_unicode_buffer(512)
                user32.GetWindowTextW(hwnd, buf, 512)
                if want in buf.value.lower():
                    found.append(hwnd)
            return True

        user32.EnumWindows(each, 0)
        return found[0] if found else 0

    def _click(self, a: dict, kind: str) -> str:
        x, y = self._point(a.get("x", 0), a.get("y", 0))
        if kind in ("click", "double_click") and str(a.get("button", "left")) == "left" and not a.get("real"):
            if (done := self._press(x, y)):
                return done
        if self._theirs():
            return _NEED_MOUSE
        self._mine = time.monotonic()
        self.mouse.position = (x, y)
        time.sleep(0.06)
        if kind == "move":
            return f"moved the mouse to {x},{y}"
        button = _BUTTONS.get(str(a.get("button", "right" if kind == "right_click" else "left")), Button.left)
        count = 2 if kind == "double_click" or a.get("double") else 1
        self.mouse.click(button, count)
        self._mine = time.monotonic()
        return f"clicked at {x},{y}"

    def _drag(self, a: dict) -> str:
        x1, y1 = self._point(a.get("x", 0), a.get("y", 0))
        x2, y2 = self._point(a.get("x2", 0), a.get("y2", 0))
        self.mouse.position = (x1, y1)
        time.sleep(0.05)
        self.mouse.press(Button.left)
        for i in range(1, 13):
            self.mouse.position = (x1 + (x2 - x1) * i // 12, y1 + (y2 - y1) * i // 12)
            time.sleep(0.02)
        self.mouse.release(Button.left)
        return f"dragged from {x1},{y1} to {x2},{y2}"

    def _scroll(self, a: dict) -> str:
        amount = int(max(-30, min(30, float(a.get("amount", -5)))))
        if "x" in a and "y" in a and amount:
            from . import hands

            x, y = self._point(a["x"], a["y"])
            if (done := hands.scroll(x, y, amount)):
                self.pointer(x, y)
                return f"{done} with your own pointer"
        if self._theirs():
            return _NEED_MOUSE if "x" in a else "not done: give x, y to scroll with your own pointer; they're using the mouse"
        self._mine = time.monotonic()
        if "x" in a and "y" in a:
            self.mouse.position = self._point(a["x"], a["y"])
            time.sleep(0.04)
        amount = int(max(-30, min(30, float(a.get("amount", -5)))))
        self.mouse.scroll(0, amount)
        self._mine = time.monotonic()
        return f"scrolled {'up' if amount > 0 else 'down'} {abs(amount)}"

    def _click_text(self, a: dict) -> str:
        if self.screen is None:
            return "can't read the screen"
        text = str(a.get("text", "")).strip()
        pos = self.screen.find_text(text)
        if pos is None:
            return f"could not find the text {text!r} on screen"
        if str(a.get("button", "left")) == "left" and not a.get("real") and (done := self._press(*pos)):
            return done
        if self._theirs():
            return _NEED_MOUSE
        self._mine = time.monotonic()
        self.mouse.position = pos
        time.sleep(0.06)
        button = _BUTTONS.get(str(a.get("button", "left")), Button.left)
        self.mouse.click(button, 2 if a.get("double") else 1)
        return f"clicked {text!r} at {pos[0]},{pos[1]}"

    # -- windows and files ------------------------------------------------------------------
    @staticmethod
    def _focus(title: str) -> str:
        want = title.lower().strip()
        if not want:
            return "no window title given"
        found = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def each(hwnd, _):
            if user32.IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(512)
                user32.GetWindowTextW(hwnd, buf, 512)
                if want in buf.value.lower():
                    found.append((hwnd, buf.value))
            return True

        user32.EnumWindows(each, 0)
        if not found:
            return f"no open window with {title!r} in its title"
        hwnd, name = found[0]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # restore
        user32.keybd_event(0x12, 0, 0, 0)  # a tap of Alt lets us take the foreground
        user32.SetForegroundWindow(hwnd)
        user32.keybd_event(0x12, 0, 2, 0)
        return f"brought {name!r} to the front"

    @staticmethod
    def _path(path: str) -> Path:
        return Path(os.path.expandvars(os.path.expanduser(path.strip().strip('"'))))

    def _read_file(self, path: str) -> str:
        p = self._path(path)
        if not p.is_file():
            return f"no file at {p}"
        data = p.read_bytes()[:200_000]
        if b"\x00" in data[:4000]:
            return f"{p} is a binary file ({p.stat().st_size} bytes)"
        text = data.decode("utf-8", errors="replace")
        return f"{p} ({p.stat().st_size} bytes):\n{text[:6000]}" + ("\n[...cut]" if len(text) > 6000 else "")

    def _write_file(self, path: str, content: str, append: bool) -> str:
        p = self._path(path)
        if BLOCKED.search(str(p)) or str(p).lower().startswith(os.environ.get("WINDIR", r"C:\Windows").lower()):
            return "refused: won't write into Windows system folders"
        kept = ""
        if p.exists() and not append:  # reversible: the old one is kept, so it doesn't need to ask
            if p.stat().st_size > 20_000_000:
                return "refused: that file is too big to keep a copy of; ask the user"
            from . import config

            folder = config.BACKUPS / "files" / datetime.now().strftime("%Y-%m-%d %H.%M.%S")
            folder.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, folder / p.name)
            kept = f" (the old one is in {folder / p.name})"
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a" if append else "w", encoding="utf-8") as f:
            f.write(content[:500_000])
        return f"{'appended to' if append else 'wrote'} {p}{kept}"

    def _recycle(self, path: str) -> str:
        """Delete the restorable way: into the Recycle Bin."""
        if not path.strip():
            return "failed: no path"
        p = self._path(path)
        if not p.exists():
            return f"failed: {p} doesn't exist"
        from . import config

        home, windir = Path.home().resolve(), os.environ.get("WINDIR", r"C:\Windows").lower()
        r = p.resolve()
        if BLOCKED.search(str(r)) or str(r).lower().startswith((windir, r"c:\program files")) or r.parent == r \
                or r in (home, *home.parents) or r.parent == home or (config.ROOT.resolve() in (r, *r.parents)
                                                                         and config.WORKSHOP.resolve() not in (r, *r.parents)):
            return "refused: that's a system, home or app folder; the user removes those themselves"
        size = r.stat().st_size if r.is_file() else sum(f.stat().st_size for _, f in zip(range(20000), r.rglob("*")) if f.is_file())
        if size > 2_000_000_000:
            return "refused: too big for the Recycle Bin, it would be gone for good; tell the user"
        how = "DeleteFile" if r.is_file() else "DeleteDirectory"
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                               "Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::"
                               f"{how}($env:CV_PATH, 'OnlyErrorDialogs', 'SendToRecycleBin')"],
                              capture_output=True, text=True, timeout=60, creationflags=_NO_WINDOW,
                              env={**os.environ, "CV_PATH": str(r)})
        if r.exists():
            return f"failed: {(proc.stderr or 'still there').strip()[:200]}"
        return f"moved {r} to the Recycle Bin (restorable from there)"

    def _close(self, name: str) -> str:
        """Close a program politely, like clicking its X: it can still ask to save."""
        name = re.sub(r"\.exe$", "", name.strip(), flags=re.I)
        if not re.fullmatch(r"[\w .-]{1,60}", name) or name.lower() in _SYSTEM_PROCS:
            return "refused: not a program it closes"
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                               "$p = @(Get-Process -Name $env:CV_NAME -ErrorAction SilentlyContinue | Where-Object MainWindowHandle -ne 0); "
                               "$p | ForEach-Object { [void]$_.CloseMainWindow() }; $p.Count"],
                              capture_output=True, text=True, timeout=30, creationflags=_NO_WINDOW, env={**os.environ, "CV_NAME": name})
        n = (proc.stdout or "0").strip()
        return f"asked {n} {name} window(s) to close (it may ask to save first)" if n not in ("", "0") else f"failed: no open {name} window"

    # -- action types -------------------------------------------------------
    def _powershell(self, command: str, risky: bool, why: str) -> str:
        if not command:
            return "empty command"
        if BLOCKED.search(command):
            return "blocked: this kind of disk or boot command is never run by voice"
        if (risky or RISKY.search(command)) and (refused := judge(command, getattr(self, "asked", ""), risky)):
            return refused
        try:
            proc = subprocess.run(
                [
                    "powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                    "-Command",
                    "[Console]::OutputEncoding = [Text.Encoding]::UTF8; " + command,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                creationflags=_NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            return "timed out after 60 seconds"
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        text = f"exit code {proc.returncode}"
        if out:
            text += f"\noutput:\n{out[:3000]}"
        if err:
            text += f"\nerrors:\n{err[:1000]}"
        return text

    def _open(self, target: str) -> str:
        if not target:
            return "nothing to open"
        if self.desk_tab is not None and re.match(r"(?i)https?://", target):
            done = self.desk_tab(target)
            if done:
                return done
        key = target.lower().removesuffix(".exe").strip()
        if key in _URI_APPS:
            target = _URI_APPS[key]
        try:
            os.startfile(target)
            return f"opened {target}"
        except OSError:
            pass
        shortcut = self._find_shortcut(key)
        if shortcut:
            os.startfile(shortcut)
            return f"opened {os.path.basename(shortcut)}"
        return f"could not find an app or path called {target!r}"

    @staticmethod
    def _find_shortcut(name: str) -> str | None:
        words = name.split()
        best = None
        for root in _START_MENUS:
            for path in glob.glob(os.path.join(root, "**", "*.lnk"), recursive=True):
                title = os.path.splitext(os.path.basename(path))[0].lower()
                if "uninstall" in title:
                    continue
                if title == name:
                    return path
                if all(w in title for w in words) and (best is None or len(title) < len(best[0])):
                    best = (title, path)
        return best[1] if best else None

    def _hotkey(self, combo: str) -> str:
        parts = [p.strip().lower() for p in re.split(r"\s*\+\s*", combo) if p.strip()]
        keys = []
        for p in parts:
            if p in _KEYS:
                keys.append(_KEYS[p])
            elif len(p) == 1:
                keys.append(KeyCode.from_char(p))
            else:
                return f"unknown key {p!r}"
        for k in keys:
            self.keyboard.press(k)
        for k in reversed(keys):
            self.keyboard.release(k)
        return f"pressed {combo}"
