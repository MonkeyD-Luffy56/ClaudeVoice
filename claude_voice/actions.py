"""Runs the actions Claude proposes, with a voice confirmation gate for anything risky."""

from __future__ import annotations

import glob
import logging
import os
import re
import subprocess
import time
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

# Always ask first, whatever Claude says.
RISKY = re.compile(
    r"(\b(remove-item|rm|del|erase|rmdir|rd|move-item|mv|move|rename-item|ren|copy-item|cp|"
    r"set-content|add-content|out-file|clear-content|new-item|"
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
    def __init__(self, confirm: Confirm, set_gestures: Callable[[bool], str], screen=None) -> None:
        self.confirm = confirm
        self.set_gestures = set_gestures
        self.screen = screen  # ScreenWatcher, for clicking on text
        self.keyboard = Keyboard()
        self.mouse = Mouse()
        self.wants_look = False  # Claude asked to see the screen again after acting
        self.drafted = False  # typed into a chat/social window during this request

    def new_request(self) -> None:
        self.drafted = False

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

    def _run(self, a: dict) -> str:
        kind = a.get("type")
        if (refusal := self._draft_guard(a, kind)) is not None:
            return refusal
        if kind == "type" and self.in_social():
            self.type_draft(str(a.get("text", "")))
            self.drafted = True
            return "typed as a draft (not sent; the user reviews and sends it)"
        if kind == "open":
            return self._open(str(a.get("target", "")).strip())
        if kind == "powershell":
            return self._powershell(str(a.get("command", "")), bool(a.get("risky")), str(a.get("why", "")))
        if kind == "keys":
            return self._hotkey(str(a.get("keys", "")))
        if kind == "type":
            self.keyboard.type(romanize(str(a.get("text", ""))))
            return "typed"
        if kind == "wait":
            time.sleep(min(float(a.get("seconds", 1)), 10))
            return "waited"
        if kind == "gestures":
            return self.set_gestures(bool(a.get("on", True)))
        if kind in ("click", "double_click", "right_click", "move"):
            return self._click(a, kind)
        if kind == "drag":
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
        if kind == "write_file":
            return self._write_file(str(a.get("path", "")), str(a.get("content", "")), bool(a.get("append")))
        return f"unknown action type {kind!r}"

    # -- mouse ---------------------------------------------------------------------------
    @staticmethod
    def _point(x, y) -> tuple[int, int]:
        """Screenshot pixels -> screen pixels."""
        from .screen import SHOT_SCALE, screen_size

        k = SHOT_SCALE[0]
        w, h = screen_size()
        return max(0, min(w - 1, round(float(x) * k))), max(0, min(h - 1, round(float(y) * k)))

    def _click(self, a: dict, kind: str) -> str:
        x, y = self._point(a.get("x", 0), a.get("y", 0))
        self.mouse.position = (x, y)
        time.sleep(0.06)
        if kind == "move":
            return f"moved the mouse to {x},{y}"
        button = _BUTTONS.get(str(a.get("button", "right" if kind == "right_click" else "left")), Button.left)
        count = 2 if kind == "double_click" or a.get("double") else 1
        self.mouse.click(button, count)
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
        if "x" in a and "y" in a:
            self.mouse.position = self._point(a["x"], a["y"])
            time.sleep(0.04)
        amount = int(max(-30, min(30, float(a.get("amount", -5)))))
        self.mouse.scroll(0, amount)
        return f"scrolled {'up' if amount > 0 else 'down'} {abs(amount)}"

    def _click_text(self, a: dict) -> str:
        if self.screen is None:
            return "can't read the screen"
        text = str(a.get("text", "")).strip()
        pos = self.screen.find_text(text)
        if pos is None:
            return f"could not find the text {text!r} on screen"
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
        if p.exists() and not append and not self.confirm(f"Should I overwrite {p.name}?"):
            return "cancelled by the user"
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a" if append else "w", encoding="utf-8") as f:
            f.write(content[:500_000])
        return f"{'appended to' if append else 'wrote'} {p}"

    # -- action types -------------------------------------------------------
    def _powershell(self, command: str, risky: bool, why: str) -> str:
        if not command:
            return "empty command"
        if BLOCKED.search(command):
            return "blocked: this kind of disk or boot command is never run by voice"
        if risky or RISKY.search(command):
            question = f"Should I {why.rstrip('.')}?" if why else "This command changes your system. Should I run it?"
            if not self.confirm(question):
                return "cancelled by the user"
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
