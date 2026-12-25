"""Her own window: a small, separate Chrome in the bottom-right corner, where she searches, reads web pages and
watches short videos on her own.

- It's her browser, not yours: its own profile (the her_browser folder, named Juniper). It's signed in only to the
  accounts you made for her, and only by you: "Open her Chrome" (her menu, or the Juniper shortcut) opens that folder
  as a normal Chrome nobody controls, where Google lets you sign in; her window waits until you close it. She finds videos
  with YouTube's Restricted Mode on (it's off only to fetch the chosen video's transcript, which it otherwise hides). Nothing about you is in it, and it never touches your browser or your tabs.
- It never takes the keyboard or the mouse from you: it's started in the background and only ever moved without
  being activated (only you move it: drag it and it stays where you put it). It hides while a full-screen program is in front (a game, a film, a presentation), fades and lets
  clicks through when your pointer comes over it (hold Alt to use it), and is smaller while you're at the PC.
- Muted, and the media keys stay yours. Her Chrome runs below normal priority, without the graphics card unless the
  window_gpu setting says otherwise, at low video quality; video pauses while the PC is busy, and the window closes if
  it uses too much memory.
- Everything here is plain Python. Playback, pictures and progress never go to Claude; at the end of a session
  studio.py makes one Claude run of what she saw and read.
- What she's in the middle of is kept in her_window.json and the .window folder of the workshop, so it goes on where
  it left off after the window, the app or the PC was closed.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.wintypes as wt
import json
import logging
import os
import re
import threading
import time
import urllib.parse
from datetime import date
from pathlib import Path

from . import config
from .presence import AWAY, Presence, full_screen

log = logging.getLogger(__name__)

PROFILE = config.ROOT / "her_browser"
STATE = config.ROOT / "her_window.json"
FOLDER = config.WORKSHOP / ".window"
TITLE = "Juniper's window"
YOURS_FLAG = config.ROOT / "her_browser.yours"  # there while you're opening her Chrome for yourself: her window steps aside
_OFFLINE = re.compile(r"net::ERR_(CERT_|SSL_|NAME_NOT_RESOLVED|INTERNET_DISCONNECTED|NETWORK_CHANGED|CONNECTION_|TIMED_OUT|"
                      r"ADDRESS_UNREACHABLE|PROXY_|TUNNEL_CONNECTION_FAILED|BAD_SSL)")  # the connection, not the page
LIMITS = {"watch_sessions": 8, "watch_minutes": 120, "window_cpu": 75, "window_ram_mb": 1200, "window_gpu": False}
_SKIP_SITES = re.compile(r"(youtube\.com|youtu\.be|facebook\.com|instagram\.com|tiktok\.com|twitter\.com|x\.com|pinterest\.|linkedin\.com|/videos?/)", re.I)  # pages she reads, not more players


def limit(name: str):
    value = config.setting(name, LIMITS[name])
    return value if isinstance(value, type(LIMITS[name])) else LIMITS[name]


def mmss(seconds: float) -> str:
    s = int(max(0, seconds))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


# -- what she's in the middle of -----------------------------------------------------------------------------------------
class Saved:
    """her_window.json: today's minutes, what to watch next, what she's seen, and the session under way."""

    def __init__(self, path: Path | None = None) -> None:
        path = self.path = path or STATE
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data = data if isinstance(data, dict) else {}
        self.day = str(data.get("day") or "")
        self.minutes = float(data.get("minutes") or 0) if self.day == date.today().isoformat() else 0.0
        self.queue = [str(q)[:120] for q in data.get("queue") or [] if str(q).strip()][:5]
        self.seen = [str(v) for v in data.get("seen") or []][-300:]
        self.turn = int(data.get("turn") or 0)
        self.session = data.get("session") if isinstance(data.get("session"), dict) else None

    def save(self) -> None:
        self.day = date.today().isoformat()
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"day": self.day, "minutes": round(self.minutes, 2), "queue": self.queue, "seen": self.seen,
                                   "turn": self.turn, "session": self.session}, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def minutes_left(self) -> float:
        return max(0.0, limit("watch_minutes") - self.minutes)


# -- the window itself (plain Win32, never activated) ----------------------------------------------------------------
_user32 = ctypes.windll.user32
_SWP = 0x0010 | 0x0200  # NOACTIVATE | NOOWNERZORDER
_TOPMOST = wt.HWND(-1)


HAND_BACK = 45.0  # seconds away from her window before it's hers again


def see_through(show: bool, over: bool, alt: bool, handed: bool, solid: bool) -> tuple[int, bool]:
    """How see-through her window is (0-255), and whether it stays solid under your pointer."""
    if not show:
        return 0, False
    if handed:
        return 255, solid
    if over and (alt or solid):
        return 255, True
    return (45, False) if over else (255, False)


def _on_her_folder() -> tuple[list, list]:
    """Chrome processes using her profile folder: (her window's, the ones you opened yourself). Hers is the Chrome
    the app controls (--remote-debugging-pipe) and its helper processes; your Chrome everywhere else isn't touched."""
    import psutil

    found, marker = [], str(PROFILE).lower()
    for p in psutil.process_iter(["name", "cmdline", "ppid"]):
        with contextlib.suppress(Exception):
            line = " ".join(p.info["cmdline"] or []).lower()
            if (p.info["name"] or "").lower() == "chrome.exe" and marker in line:
                found.append((p, line))
    opened = {p.pid for p, line in found if "--type=" not in line and "--remote-debugging-pipe" not in line}  # by you
    yours = [p for p, line in found if p.pid in opened or p.info["ppid"] in opened]
    hers = [p for p, _ in found if p not in yours]  # her window's, and any helpers it left behind
    return hers, yours


def her_processes() -> list:
    """Her window's Chrome processes (not a Chrome you opened on her folder)."""
    return _on_her_folder()[0]


def yours_open() -> bool:
    """You have her Chrome open yourself (to sign her in, say), or are just opening it."""
    return YOURS_FLAG.exists() or bool(_on_her_folder()[1])


def _chrome_exe() -> str | None:
    for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")):
        if base and (exe := os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")) and os.path.exists(exe):
            return exe
    return None


def _name_profile() -> None:
    """Call her Chrome profile Juniper (shown in its window and on its taskbar button). Only while it's closed."""
    for path, keys in ((PROFILE / "Default" / "Preferences", ("profile",)), (PROFILE / "Local State", ("profile", "info_cache", "Default"))):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            node = data
            for k in keys:
                node = node.setdefault(k, {})
            if node.get("name") != "Juniper":
                node.update(name="Juniper", using_default_name=False, is_using_default_name=False)
                path.write_text(json.dumps(data), encoding="utf-8")
        except (OSError, ValueError, AttributeError):
            pass


def open_for_you(url: str = "https://accounts.google.com/") -> str:
    """Open her Chrome folder as a normal Chrome window for you (not controlled by anything, so Google allows signing in).
    Her window steps aside first and stays closed until you close this one. Returns what happened, to tell you."""
    exe = _chrome_exe()
    if not exe:
        return "I couldn't find Google Chrome on this PC."
    import subprocess

    YOURS_FLAG.write_text(str(os.getpid()), encoding="utf-8")
    try:
        end = time.monotonic() + 20
        while her_processes() and time.monotonic() < end:  # her session notices the flag and closes her window
            time.sleep(0.5)
        close_leftovers()  # still there: only her window's Chrome, never yours
        end = time.monotonic() + 10
        while her_processes() and time.monotonic() < end:  # all gone, or the new one finds the folder in use and quits
            time.sleep(0.3)
        time.sleep(1)
        if not _on_her_folder()[1]:
            PROFILE.mkdir(parents=True, exist_ok=True)
            _name_profile()
            _closed_cleanly()
        subprocess.Popen([exe, f"--user-data-dir={PROFILE}", "--profile-directory=Default", "--no-first-run",
                          "--no-default-browser-check", url])
        time.sleep(3)
    finally:
        YOURS_FLAG.unlink(missing_ok=True)
    log.info("her window: her Chrome opened for you")
    return "Her Chrome is open for you. Sign in with the accounts you made for me; my window waits until you close it."


def close_leftovers() -> int:
    """Close her window's Chrome if it outlived the app (only hers: never a Chrome you opened, even on her folder)."""
    import psutil

    left = her_processes()
    for p in left:
        with contextlib.suppress(Exception):
            p.kill()
    with contextlib.suppress(Exception):
        psutil.wait_procs(left, timeout=5)
    return len(left)


def _closed_cleanly() -> None:
    """Tell her Chrome its last run ended normally, so it doesn't offer to restore pages."""
    prefs = PROFILE / "Default" / "Preferences"
    try:
        data = json.loads(prefs.read_text(encoding="utf-8"))
        data.setdefault("profile", {}).update(exit_type="Normal", exited_cleanly=True)
        prefs.write_text(json.dumps(data), encoding="utf-8")
    except (OSError, ValueError, AttributeError):
        pass


def _work_area() -> tuple[int, int, int, int]:
    r = wt.RECT()
    _user32.SystemParametersInfoW(48, 0, ctypes.byref(r), 0)
    return r.left, r.top, r.right, r.bottom


class Keeper:
    """Keeps her window where it belongs, twice a second, and watches what it costs."""

    def __init__(self, presence: Presence, hidden=lambda: bool(config.setting("window_hidden", False))) -> None:
        self.presence, self.hidden = presence, hidden
        self.hwnd = 0
        self.blocked = False  # a full-screen program is in front
        self.strained = False  # the PC is busy: no video now
        self.too_big = False  # her browser uses too much memory, or the PC is nearly out of it
        self.rss = 0
        self.faded = -1  # how see-through it is now (0 to 255)
        self._placed: tuple | None = None
        self._moved = False  # you moved it: it stays where you put it
        self._floor = (0, 0)  # Chrome won't make it smaller than this
        self._pids: set[int] = set()
        self._busy_reads = 0
        self.yours = 0  # the window that had the keyboard before hers took it
        self._clicked = False  # you clicked her window yourself: it may keep the keyboard
        self.handed = False  # you're using her window: she waits and leaves it alone
        self._solid = False  # you tapped Alt over it: it stays solid while your pointer is on it
        self._used = 0.0  # when you last had your pointer on it or its keyboard
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="her-window", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        tick = 0
        while not self._stop.wait(0.25):
            try:
                if tick % 20 == 0:
                    self._resources()
                self._find()
                self.give_back()
                if self.hwnd and tick % 2 == 0:
                    self.presence.update()
                    self._keep()
            except Exception:
                log.exception("her window")
            tick += 1

    @property
    def open(self) -> bool:
        return self._thread.is_alive() and not self._stop.is_set()

    def hand(self, on: bool) -> None:
        """You take her window (or give it back)."""
        if on != self.handed:
            log.info("her window: %s", "yours now; she waits" if on else "back to her")
        self.handed, self._used = on, time.monotonic()
        if not on:
            self._solid = False

    def give_back(self) -> None:
        """Her window never keeps the keyboard unless you clicked it: Chrome sometimes takes it when it starts."""
        fg = _user32.GetForegroundWindow()
        pid = wt.DWORD()
        _user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        if not fg or pid.value not in self._pids:
            self.yours, self._clicked = fg or self.yours, False
            return
        if self._solid and not self.handed:  # you clicked it after tapping Alt over it: it's yours
            self.hand(True)
        if self.handed or self._clicked or _user32.GetAsyncKeyState(0x01) & 0x8000:
            self._clicked = True  # you did that
            return
        if not (self.yours and _user32.IsWindow(self.yours)):  # not known: the window just under hers
            below = _user32.GetWindow(fg, 2)  # GW_HWNDNEXT
            while below:
                p = wt.DWORD()
                _user32.GetWindowThreadProcessId(below, ctypes.byref(p))
                if _user32.IsWindowVisible(below) and _user32.GetWindowTextLengthW(below) and p.value not in self._pids \
                        and not _user32.GetWindowLongW(below, -20) & 0x80:  # not a tool window
                    self.yours = below
                    break
                below = _user32.GetWindow(below, 2)
        if self.yours and _user32.IsWindow(self.yours):
            # Windows only lets the keyboard be handed on between windows that share input for a moment: hers, yours
            # and this thread join hers just for the switch (tried on this PC: the plain call is refused after her first start)
            hers_t = _user32.GetWindowThreadProcessId(fg, None)
            joined = [t for t in (ctypes.windll.kernel32.GetCurrentThreadId(), _user32.GetWindowThreadProcessId(self.yours, None))
                      if t != hers_t and _user32.AttachThreadInput(t, hers_t, True)]
            try:
                _user32.BringWindowToTop(self.yours)
                _user32.SetForegroundWindow(self.yours)
            finally:
                for t in joined:
                    _user32.AttachThreadInput(t, hers_t, False)

    def _find(self) -> None:
        if self.hwnd and _user32.IsWindow(self.hwnd):
            return
        self.hwnd, found = 0, []

        @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        def each(hwnd, _):
            pid = wt.DWORD()
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in self._pids and _user32.GetWindowTextLengthW(hwnd) > 0:
                name = ctypes.create_unicode_buffer(64)
                _user32.GetClassNameW(hwnd, name, 64)
                style = _user32.GetWindowLongW(hwnd, -16) & 0xFFFFFFFF
                if name.value == "Chrome_WidgetWin_1" and style & 0x00C00000 == 0x00C00000 and not style & 0x80000000:
                    found.append(hwnd)  # its window has a title bar; Chrome's bubbles and menus are popups
            return True

        _user32.EnumWindows(each, 0)
        if found:
            self.hwnd = found[0]

    def target(self) -> tuple[int, int, int, int]:
        """Bottom-right of the work area (above the taskbar); bigger while you're away."""
        dpi = _user32.GetDpiForWindow(self.hwnd) if self.hwnd else 96
        k = (dpi or 96) / 96
        width = max(int((640 if self.presence.state == AWAY else 400) * k), self._floor[0])
        height = max(int(width * 9 / 16 + 32 * k), self._floor[1])  # the video, and the window's title bar
        left, top, right, bottom = _work_area()
        margin = int(12 * k)
        return right - width - margin, bottom - height - margin, width, height

    def _keep(self) -> None:
        hwnd = self.hwnd
        self.blocked = full_screen({hwnd})
        if not _user32.IsWindowVisible(hwnd):
            _user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
        r = wt.RECT()
        _user32.GetWindowRect(hwnd, ctypes.byref(r))
        now = (r.left, r.top, r.right - r.left, r.bottom - r.top)
        if self._placed and now != self._placed and not self._moved:
            if _user32.GetAsyncKeyState(0x01) & 0x8000:  # moved with the mouse button down: that's you
                self._moved = True
            elif now[2] > self._placed[2] or now[3] > self._placed[3]:  # Chrome keeps a minimum size
                self._floor = (max(self._floor[0], now[2]), max(self._floor[1], now[3]))
        want = now if self._moved else self.target()
        if want != now or not _user32.GetWindowLongW(hwnd, -20) & 0x8:
            _user32.SetWindowPos(hwnd, _TOPMOST, *want, _SWP)
            self._placed = want
        self._see_through(hwnd, r, not self.hidden() and not self.blocked)

    def _see_through(self, hwnd: int, r: wt.RECT, show: bool) -> None:
        """Hidden (by you, or for a full-screen program): fully see-through. Your pointer over it: almost see-through
        and clicks go to what's under it, unless you tap Alt: then it's solid while your pointer stays on it, and a
        click makes it yours. (Not hidden the Windows way: Chrome's page can crash when a hidden window is shown
        again while its video is paused.)"""
        p = wt.POINT()
        _user32.GetCursorPos(ctypes.byref(p))
        over = r.left - 8 <= p.x <= r.right + 8 and r.top - 8 <= p.y <= r.bottom + 8
        alt = bool(_user32.GetAsyncKeyState(0x12) & 0x8000)
        now = time.monotonic()
        if self.handed:
            if over or _user32.GetForegroundWindow() == hwnd:
                self._used = now
            elif now - self._used > HAND_BACK:  # you've gone back to your own things
                self.hand(False)
        alpha, self._solid = see_through(show, over, alt, self.handed, self._solid)
        if alpha == self.faded:
            return
        style = _user32.GetWindowLongW(hwnd, -20)
        _user32.SetWindowLongW(hwnd, -20, (style | 0x80000 | 0x20) if alpha < 255 else (style | 0x80000) & ~0x20)  # LAYERED, TRANSPARENT
        _user32.SetLayeredWindowAttributes(hwnd, 0, alpha, 2)
        self.faded = alpha

    def _resources(self) -> None:
        import psutil

        from .perf import ram_free

        procs = her_processes()
        self._pids = {p.pid for p in procs}
        rss = 0
        for p in procs:
            with contextlib.suppress(Exception):
                if p.nice() != psutil.BELOW_NORMAL_PRIORITY_CLASS:
                    p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
                    p.ionice(psutil.IOPRIO_LOW)
                rss += p.memory_info().private  # its own memory: resident sizes count what the processes share many times
        self.rss = rss
        self.too_big = rss > limit("window_ram_mb") * 2**20 or bool(procs) and ram_free() < 0.6
        cpu = psutil.cpu_percent(None)
        busy = cpu > limit("window_cpu")
        calm = cpu < limit("window_cpu") - 10
        self._busy_reads = min(3, self._busy_reads + 1) if busy else max(0, self._busy_reads - 1) if calm else self._busy_reads
        self.strained = self._busy_reads >= 3 or (self.strained and self._busy_reads > 0)


# -- the browser in it (Playwright, all on the thread that opened it) -----------------------------------------------
_FILL = """#masthead-container,ytd-masthead{display:none!important}
#movie_player{position:fixed!important;inset:0!important;width:100vw!important;height:100vh!important;z-index:99999!important;background:#000!important}
#movie_player video{width:100vw!important;height:100vh!important;left:0!important;top:0!important;object-fit:contain!important}
#movie_player .ytp-chrome-top,#movie_player .ytp-ce-element,#movie_player .ytp-pause-overlay{display:none!important}
html,body{overflow:hidden!important}"""
_NAMED = """() => { const t = document.title || '';
  if (!t.startsWith("Juniper's window")) document.title = "Juniper's window — " + t; }"""
_RESULTS = """() => { const out = [];
  const walk = o => { if (!o || typeof o !== 'object') return; if (o.videoRenderer) { const v = o.videoRenderer;
      out.push({id: v.videoId, title: (v.title?.runs || []).map(r => r.text).join(''), len: v.lengthText?.simpleText || '',
                channel: v.ownerText?.runs?.[0]?.text || ''}); return; }
    for (const k in o) walk(o[k]); };
  walk(window.ytInitialData); return out.slice(0, 20); }"""
_DETAILS = """() => { const d = window.ytInitialPlayerResponse?.videoDetails || {};
  return {title: d.title || '', channel: d.author || '', seconds: +d.lengthSeconds || 0, live: !!d.isLiveContent,
          description: (d.shortDescription || '').slice(0, 1500)} }"""
_TRANSCRIPT = """async () => { const sleep = ms => new Promise(r => setTimeout(r, ms));
  document.querySelector('#description-inline-expander, ytd-text-inline-expander')?.click(); await sleep(600);
  const b = [...document.querySelectorAll('button')].find(b => /show transcript/i.test(b.getAttribute('aria-label') || b.innerText || ''));
  if (!b) return []; b.click();
  for (let i = 0; i < 40; i++) { await sleep(250);
    const s = [...document.querySelectorAll('ytd-transcript-segment-renderer, transcript-segment-view-model')];
    if (s.length) return s.map(x => x.innerText.replace(/\\s+/g, ' ').trim()); }
  return []; }"""
_PLAYER = """() => { const v = document.querySelector('video'), p = document.getElementById('movie_player');
  if (!v) return null;
  const ad = !!(p && p.classList.contains('ad-showing'));
  return {t: v.currentTime, d: v.duration || 0, paused: v.paused, ended: v.ended, ad, muted: v.muted}; }"""
_MUTE = """() => { document.getElementById('movie_player')?.mute?.();
  document.querySelectorAll('video, audio').forEach(m => { m.muted = true; })"""
_TEXT = """() => { const pick = [document.querySelector('article'), document.querySelector('main'), document.body]
    .find(e => e && (e.innerText || '').length > 1500) || document.body;
  const text = (pick?.innerText || '').replace(/\\n{3,}/g, '\\n\\n').trim();
  return {title: document.title.replace(/^Juniper's window — /, ''), text: text.slice(0, 20000)}; }"""


_SKIP = ".ytp-ad-player-overlay-layout__skip-or-preview-container button, .ytp-skip-ad-button, .ytp-ad-skip-button-modern, .ytp-ad-skip-button"


class TooBig(Exception):
    """One page was too big for her window: it's skipped, the session goes on."""


class Stopped(Exception):
    """You stopped her (or paused her for a long time): the session ends here, and is kept to go on with if paused."""


class Browser:
    def __init__(self, presence: Presence, stop=lambda: False, paused=lambda: bool(config.setting("window_paused", False)),
                 keeper: Keeper | None = None) -> None:
        self.presence, self.stop, self.paused = presence, stop, paused
        self.keeper = keeper or Keeper(presence)
        self._pw = self._ctx = self.page = None

    def __enter__(self) -> "Browser":
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        try:
            self._launch()
        except Exception:
            self._pw.stop()
            raise
        self.keeper.start()
        return self

    def _launch(self) -> None:
        """Start her Chrome. Its one window is opened by Chrome itself, in the background: pages made through
        Playwright would come to the front, so none are."""
        if yours_open():
            raise Stopped("you have her Chrome open")
        close_leftovers()
        PROFILE.mkdir(parents=True, exist_ok=True)
        _name_profile()
        _closed_cleanly()
        before = _user32.GetForegroundWindow()
        self.keeper.yours = self.keeper.yours or before
        x, y, w, h = self.keeper.target()
        # no --mute-audio: her videos are muted in the page, so you can unmute one while it's yours; pages may not
        # start sound on their own (Chrome's usual rule), and she doesn't load their media at all
        args = ["--app=about:blank", f"--window-position={x},{y}", f"--window-size={w},{h}", "--no-first-run", "--no-default-browser-check", "--disable-sync",
                "--disable-features=CalculateNativeWinOcclusion,HardwareMediaKeyHandling,GlobalMediaControls,MediaSessionService",
                "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding", "--disable-notifications",
                "--renderer-process-limit=2", "--disable-extensions", "--hide-crash-restore-bubble", "--disable-session-crashed-bubble"]
        if not limit("window_gpu"):
            args.append("--disable-gpu")
        self._ctx = self._pw.chromium.launch_persistent_context(
            str(PROFILE), channel="chrome", headless=False, no_viewport=True, args=args, locale="en-US",
            ignore_default_args=["--enable-automation"])
        self._ctx.add_init_script("setInterval(" + _NAMED + ", 1000)")
        self.page = self._ctx.pages[0] if self._ctx.pages else self._ctx.wait_for_event("page", timeout=10000)
        self.keeper._pids = {p.pid for p in her_processes()}
        for _ in range(20):  # if Chrome took the keyboard as it started, give it back
            self.keeper.give_back()
            time.sleep(0.05)

    def _relaunch(self) -> None:
        with contextlib.suppress(Exception):
            self._ctx.close()
        self._launch()

    def __exit__(self, *exc) -> None:
        self.keeper.stop()
        with contextlib.suppress(Exception):
            self._ctx.close()
        with contextlib.suppress(Exception):
            self._pw.stop()
        close_leftovers()

    # -- helpers ------------------------------------------------------------------------------------------------------
    def _go(self, url: str, wait: float = 2.0, waits=(20, 60, 120)) -> None:
        """Open a page. If the connection is down (or something on the network answers for the site, the certificate
        errors), no error page stays up: she waits and tries again, then pauses the session to go on later."""
        self._wait_for_you()
        for extra in self._ctx.pages[1:]:  # one tab only
            with contextlib.suppress(Exception):
                extra.close()
        for pause in (*waits, None):
            try:
                self.page.goto(url, wait_until="domcontentloaded", timeout=25000)
                break
            except Exception as exc:
                if not _OFFLINE.search(str(exc)):
                    raise
                with contextlib.suppress(Exception):
                    self.page.goto("about:blank")
                if pause is None:
                    raise Stopped("the connection was down") from exc
                log.info("her window: the connection is down (%s); trying again in %d s", str(exc).splitlines()[0][:70], pause)
                end = time.monotonic() + pause
                while time.monotonic() < end:
                    if self.stop():
                        raise Stopped("stopped")
                    if YOURS_FLAG.exists():
                        raise Stopped("you're opening her Chrome")
                    time.sleep(1)
        self.page.wait_for_timeout(int(wait * 1000))

    def _wait_for_you(self) -> None:
        """While you're using her window she doesn't touch it."""
        while self.keeper.handed:
            if self.stop():
                raise Stopped("stopped")
            time.sleep(1)

    def _hold(self) -> bool:
        """Should she wait now? (yours, paused by you, a full-screen program in front, or the PC is busy.) Raises when stopped."""
        if self.stop():
            raise Stopped("stopped")
        if YOURS_FLAG.exists():
            raise Stopped("you're opening her Chrome")
        if self.keeper.handed:
            return True
        if self.keeper.too_big:
            raise Stopped("her window used too much memory")
        return self.paused() or self.keeper.blocked or self.keeper.strained

    def _restricted(self, on: bool) -> None:
        """YouTube's Restricted Mode, and English pages."""
        with contextlib.suppress(Exception):
            self._ctx.clear_cookies(name="PREF", domain=".youtube.com")
        self._ctx.add_cookies([{"name": "PREF", "value": ("f2=8000000&" if on else "") + "hl=en", "domain": ".youtube.com", "path": "/"}])

    def _quality(self) -> None:
        q = "medium" if self.presence.state == AWAY else "small"  # 360p away, 240p while you're here
        with contextlib.suppress(Exception):
            self.page.evaluate(f"() => document.getElementById('movie_player')?.setPlaybackQualityRange?.('{q}', '{q}')")

    # -- searching ----------------------------------------------------------------------------------------------------
    def find_videos(self, query: str) -> list[dict]:
        self._restricted(True)
        self._go("https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query) + "&hl=en", 2.5)
        found = []
        for v in self.page.evaluate(_RESULTS) or []:
            parts = [int(x) for x in re.findall(r"\d+", v.get("len") or "")]
            if v.get("id") and parts:
                seconds = 0
                for x in parts:
                    seconds = seconds * 60 + x
                found.append({"id": v["id"], "title": str(v.get("title") or "")[:200], "channel": str(v.get("channel") or "")[:80], "seconds": seconds})
        return found

    def find_pages(self, query: str, most: int = 2) -> list[str]:
        try:
            self._go("https://html.duckduckgo.com/html/?q=" + urllib.parse.quote_plus(query), 1.5)
            links = self.page.evaluate("() => [...document.querySelectorAll('.result:not(.result--ad) a.result__a')].map(a => a.href)") or []
        except Stopped:
            raise
        except Exception as exc:  # slow, or asking whether she's a robot: Wikipedia instead
            log.info("her window: the web search didn't answer (%s)", str(exc).splitlines()[0][:80])
            links = []
        out = []
        for href in links:
            real = urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("uddg", [href])[0]
            if real.startswith("http") and not _SKIP_SITES.search(real) and not real.lower().endswith(".pdf") and real not in out:
                out.append(real)
        words = query.split()
        tries = list(dict.fromkeys([query, " ".join(words[:3]), " ".join(words[:2])]))  # it wants every word to match
        while not out and tries:  # the search page didn't answer: Wikipedia's own search
            try:
                self._go("https://en.wikipedia.org/w/index.php?fulltext=1&ns0=1&search=" + urllib.parse.quote_plus(tries.pop(0)), 1.0)
                out = [h for h in self.page.evaluate("() => [...document.querySelectorAll('.mw-search-result-heading a')].map(a => a.href)") or []][:most]
            except Stopped:
                raise
            except Exception as exc:  # slow: try the shorter search, or read nothing this time
                log.info("her window: Wikipedia didn't answer (%s)", str(exc).splitlines()[0][:80])
        return out[:most]

    # -- reading ------------------------------------------------------------------------------------------------------
    def read(self, url: str, seconds: float = 25.0) -> dict:
        """Open a page and read it, scrolling down it as she goes. Text only: its pictures, videos and fonts aren't
        loaded, which keeps her window small. A page too big even so is left, not the session."""
        def light(route) -> None:
            if route.request.resource_type in ("image", "media", "font"):
                route.abort()
            else:
                route.continue_()

        self.page.route("**/*", light)
        try:
            self._go(url, 1.5)
            got = self.page.evaluate(_TEXT) or {}
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                if self._hold():
                    time.sleep(1)
                    continue
                with contextlib.suppress(Exception):
                    self.page.mouse.wheel(0, 300)  # inside her page only: your mouse isn't involved
                time.sleep(2)
            return {"url": self.page.url or url, "title": str(got.get("title") or "")[:200], "text": str(got.get("text") or "")}
        except Stopped as why:
            if "memory" not in str(why):
                raise
            self._let_go()
            raise TooBig("that page was too big for her window") from None
        finally:
            with contextlib.suppress(Exception):
                self.page.unroute("**/*", light)

    def _let_go(self) -> None:
        """Leave a page that was too big, and wait until her window is small again (or stop)."""
        with contextlib.suppress(Exception):
            self.page.goto("about:blank", timeout=10000)
        for _ in range(8):
            time.sleep(1.5)
            if not self.keeper.too_big:
                return
        raise Stopped("her window used too much memory")

    # -- watching -----------------------------------------------------------------------------------------------------
    def details(self, video_id: str) -> dict:
        """Open the video's page: what it is, and its transcript if it has one. The video was found in Restricted Mode;
        it's off here because it hides transcripts."""
        self._restricted(False)
        self._go(f"https://www.youtube.com/watch?v={video_id}&hl=en", 2.5)
        with contextlib.suppress(Exception):
            self.page.evaluate(_MUTE + "; document.querySelector('video')?.pause(); }")
        d = self.page.evaluate(_DETAILS) or {}
        try:
            lines = self.page.evaluate(_TRANSCRIPT) or []
        except Exception:
            lines = []
        d["transcript"] = [str(x) for x in lines][:3000]
        return d

    def watch(self, start: float, most: float, progress=lambda t, watched, frame=None: None) -> dict:
        """Play the open video from `start` for up to `most` seconds of real watching. Ads, pauses and full-screen
        moments don't count. Returns where it got to, how much was watched and why it ended."""
        import cv2
        import numpy as np

        def begin() -> None:
            self.page.add_style_tag(content=_FILL)
            self.page.evaluate(_MUTE + "; document.querySelector('video')?.play()?.catch(() => {}); }")
            self._quality()

        video = urllib.parse.parse_qs(urllib.parse.urlparse(self.page.url).query).get("v", [""])[0]

        def again() -> None:
            """Load the video afresh (it stalled, or the page crashed) and go on from the same place."""
            self._go(f"https://www.youtube.com/watch?v={video}&hl=en&t={int(where)}s", 2.5)
            begin()

        begin()
        watched, last, last_shot, last_save, held_since, why = 0.0, None, 0.0, 0.0, 0.0, "the end"
        small, where, seek, seeks, ads, stall, retries = None, start, start, 0, 0, 0, 0
        ad_at, stuck = None, 0
        lent = False
        while True:
            if self.keeper.handed:  # yours: she doesn't touch the page, and the wait doesn't count against her
                if self.stop():
                    raise Stopped("stopped")
                lent, last, held_since = True, None, 0.0
                with contextlib.suppress(Exception):
                    self.page.wait_for_timeout(1000)  # keeps up with what you do in it, without touching it
                continue
            if lent:  # back to her: her video, muted, from where you left it (or where she was, if you went elsewhere)
                lent, stall, seek = False, 0, None
                with contextlib.suppress(Exception):
                    for extra in self._ctx.pages[1:]:
                        extra.close()
                try:
                    url = "" if self.page.is_closed() else self.page.evaluate("() => location.href")
                except Exception:
                    url = ""
                if f"v={video}" not in url:
                    if self.page.is_closed():
                        self.page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
                    again()
                else:
                    begin()
            hold = self._hold()
            try:
                st = self.page.evaluate(_PLAYER)
            except Exception as exc:
                if "crash" not in str(exc).lower() or retries >= 2 or not video:
                    raise
                retries += 1
                log.warning("her window: the page crashed; starting her Chrome again")
                self._relaunch()
                again()
                last, seek, stall = None, where, 0
                continue
            if st is None:
                why = "the video wouldn't play"
                break
            now = time.monotonic()
            if hold:
                if not st["paused"]:
                    self.page.evaluate("() => document.querySelector('video')?.pause()")
                held_since = held_since or now
                if now - held_since > 1800:
                    raise Stopped("paused for a long time")
                last = None
                time.sleep(1)
                continue
            held_since = 0.0
            if not st.get("muted", True):  # only you unmute it, while it's yours
                self.page.evaluate(_MUTE + " }")
            if st["ad"]:  # ads: wait them out (YouTube's own skip button is pressed when it shows); they don't count
                ads += 1
                with contextlib.suppress(Exception):  # a click inside her page (YouTube ignores scripted ones); not your mouse
                    skip = self.page.locator(_SKIP).first
                    if skip.is_visible(timeout=200):
                        skip.click(timeout=1000)
                if st["paused"]:  # an ad left paused never ends
                    self.page.evaluate("() => { document.querySelector('video')?.play()?.catch(() => {}); }")
                stuck = stuck + 1 if ad_at is not None and abs(st["t"] - ad_at) < 0.05 else 0
                ad_at = st["t"]
                if ads > 150 or stuck > 20 and retries >= 2:
                    why = "too many ads"
                    break
                if stuck > 20:  # an ad that doesn't move: load the video again
                    retries += 1
                    again()
                    stuck = 0
                last, stall = None, 0
                time.sleep(1)
                continue
            ad_at, stuck = None, 0
            stall = stall + 1 if not st["paused"] and (not st["d"] or last is not None and st["t"] <= last + 0.05) else 0
            if stall > 20:  # not moving, and no ad: load it again
                if retries >= 2 or not video:
                    why = "the video stalled"
                    break
                retries += 1
                log.warning("her window: the video stalled; loading it again")
                again()
                last, seek, stall = None, where, 0
                continue
            if seek is not None:  # go to where it got to last time, once the ads are over (checked: the player can undo it)
                if abs(st["t"] - seek) > 3 and seeks < 5:
                    self.page.evaluate(f"() => {{ document.querySelector('video').currentTime = {seek:.1f}; }}")
                    seeks += 1
                else:
                    seek, seeks = None, 0
                last = None
                time.sleep(1)
                continue
            if st["paused"] and not st["ended"]:  # (play() returns a promise: never wait for it)
                self.page.evaluate("() => { document.querySelector('video')?.play()?.catch(() => {}); }")
            if not st["paused"]:
                if last is not None and 0 < st["t"] - last < 5:
                    watched += st["t"] - last
                    where = st["t"]  # only where it was really playing (a stalled player says 0:00)
                last = st["t"]
                if now - last_shot >= 5:
                    last_shot = now
                    with contextlib.suppress(Exception):
                        jpg = self.page.screenshot(type="jpeg", quality=70, timeout=3000)
                        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_GRAYSCALE)
                        thumb = cv2.resize(img, (32, 18), interpolation=cv2.INTER_AREA).astype(np.int16)
                        if small is None or float(np.abs(thumb - small).mean()) > 12:  # something new on screen
                            small = thumb
                            progress(st["t"], watched, jpg)
                if now - last_save >= 10:
                    last_save = now
                    progress(st["t"], watched)
                    self._quality()
            else:
                last = None
            if st["ended"] or (st["d"] and st["t"] >= st["d"] - 1):
                break
            if watched >= most:
                why = "her time for today"
                break
            time.sleep(1)
        final = self.page.evaluate(_PLAYER) or {}
        progress(final.get("t", last or start), watched)
        return {"position": float(final.get("t") or last or start), "watched": watched, "why": why}


if __name__ == "__main__":  # the Juniper shortcut: python -m claude_voice.browsing --open [url]
    import sys

    if "--open" in sys.argv:
        rest = sys.argv[sys.argv.index("--open") + 1:]
        open_for_you(*rest[:1])
