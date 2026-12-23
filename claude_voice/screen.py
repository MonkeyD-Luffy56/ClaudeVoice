"""Local screen awareness: no tokens, nothing leaves the PC.

ScreenWatcher runs in the background and keeps a small picture of what you are doing:
- which app and window is in front, and what kind of thing it is (video, music, code,
  chat, reading, browsing, game...)
- where on screen things are moving (so the mascot can look at it) and scene cuts
- the text on screen, read with Windows' built-in OCR every few seconds, and a mood
  from it (errors make the mascot worried, "congratulations" makes it cheer)
- a local activity log (activity.jsonl) of which windows you used and for how long

Only when you ask ("Claude, what's on my screen?") is a screenshot sent to Claude.
"""

from __future__ import annotations

import asyncio
import ctypes
import ctypes.wintypes as wt
import json
import logging
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from . import config

log = logging.getLogger(__name__)
user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32
dwmapi = ctypes.windll.dwmapi
user32.GetForegroundWindow.restype = wt.HWND
user32.GetDC.restype = wt.HDC
user32.GetDC.argtypes = [wt.HWND]
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.BitBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD]
gdi32.StretchBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.DWORD]
gdi32.SetStretchBltMode.argtypes = [wt.HDC, ctypes.c_int]
gdi32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]


# -- capture --------------------------------------------------------------------
def grab(left: int, top: int, width: int, height: int, shrink: tuple[int, int] | None = None) -> np.ndarray:
    """Screenshot of a screen region as a BGR array (physical pixels), or shrunk to (width, height):
    Windows does the shrinking, which is much cheaper than copying every pixel here first."""
    from_w, from_h = max(width, 1), max(height, 1)
    width, height = shrink or (from_w, from_h)
    hdc = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, width, height)
    old = gdi32.SelectObject(mem, bmp)
    try:
        if shrink:
            gdi32.SetStretchBltMode(mem, 4)  # HALFTONE: averages the pixels
            gdi32.StretchBlt(mem, 0, 0, width, height, hdc, left, top, from_w, from_h, 0x00CC0020 | 0x40000000)
        else:
            gdi32.BitBlt(mem, 0, 0, width, height, hdc, left, top, 0x00CC0020 | 0x40000000)  # SRCCOPY|CAPTUREBLT
        buf = np.empty((height, width, 4), np.uint8)
        bmi = (ctypes.c_uint32 * 10)(40, width, ctypes.c_uint32(-height).value, 1 | (32 << 16), 0, 0, 0, 0, 0, 0)
        gdi32.GetDIBits(mem, bmp, 0, height, buf.ctypes.data, bmi, 0)
    finally:
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, hdc)
    return buf[:, :, :3]


def presenting(title: str = "") -> bool:
    """Is a presentation being given (Windows' own presentation mode, or a slide show in front)?"""
    state = ctypes.c_int(0)
    try:
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0 and state.value == 4:
            return True
    except (AttributeError, OSError):
        pass
    return bool(re.search(r"slide show|presenter view|now presenting", title, re.I))


_WNF_QUIET = ctypes.c_ulonglong(0x0D83063EA3BF1C75)  # Focus assist / Do not disturb profile


def do_not_disturb() -> bool:
    """Has the user told Windows not to disturb them: Do not disturb or Focus assist, notifications off, or Windows'
    own busy, full-screen, presentation or quiet-time state?"""
    state = ctypes.c_int(0)
    try:
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0 and state.value in (2, 3, 4, 6):
            return True
    except (AttributeError, OSError):
        pass
    try:
        value, size, stamp = ctypes.c_uint32(0), ctypes.c_ulong(4), ctypes.c_ulong(0)
        if ctypes.windll.ntdll.NtQueryWnfStateData(ctypes.byref(_WNF_QUIET), None, None, ctypes.byref(stamp), ctypes.byref(value),
                                                   ctypes.byref(size)) == 0 and size.value >= 4 and value.value:
            return True
    except (AttributeError, OSError):
        pass
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings") as k:
            return winreg.QueryValueEx(k, "NOC_GLOBAL_SETTING_TOASTS_ENABLED")[0] == 0
    except (OSError, ImportError):
        return False


def screen_size() -> tuple[int, int]:
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


SHOT_SCALE = [1.0]  # screen pixels per screenshot pixel, for the last screenshot sent to Claude

# Windows whose contents never leave this PC: they're blacked out of every screenshot sent to Claude.
PRIVATE = re.compile(
    r"password|passkey|bitwarden|1password|keepass|lastpass|dashlane|authenticator|\bbank|netbanking|"
    r"paypal|\bupi\b|paytm|phonepe|gpay|credit card|aadhaar|\bpan card|"
    r"\bkyc\b|\.env\b|\.pem\b|\.pfx\b|\.key\b|\bkeys?\b|api[ _-]?key|secret|credential|\btokens?\b|"
    r"\bwallet\b|seed phrase|recovery (code|phrase)|\botp\b",
    re.I,
)


def private_windows() -> list[tuple[str, tuple[int, int, int, int], list[tuple[int, int, int, int]]]]:
    """Visible windows whose title looks private: (title, rect, rects of normal windows on top of it)."""
    found, above = [], []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def each(hwnd, _):  # EnumWindows goes from the top of the stack down
        if user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
            cloaked = ctypes.c_int(0)
            dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
            if not cloaked.value:
                title = window_title(hwnd)
                rect = frame_rect(hwnd)
                if title and PRIVATE.search(title):
                    found.append((title, rect, list(above)))
                ex = user32.GetWindowLongW(hwnd, -20)
                # only solid, ordinary windows count as covering it: not see-through or layered
                # overlays (like the mascot itself), whose clear parts would show the private window
                if title and not ex & (0x20 | 0x80 | 0x80000) and rect[2] > rect[0] and rect[3] > rect[1]:
                    above.append(rect)
        return True

    user32.EnumWindows(each, 0)
    return found


def redact(img, origin=(0, 0)) -> int:
    """Black out the visible parts of private windows in a screen image (in place). Returns how many."""
    n = 0
    ox, oy = origin
    H, W = img.shape[:2]
    for _title, (l, t, r, b), covers in private_windows():
        l, t = max(l - ox, 0), max(t - oy, 0)
        r, b = min(r - ox, W), min(b - oy, H)
        if r <= l or b <= t:
            continue
        # copy taken after any private window above was already blacked out, so restoring
        # the windows on top never brings back another private window
        before = img[t:b, l:r].copy()
        patch = np.zeros((b - t, r - l, img.shape[2]), np.uint8)
        patch[:, :, :3] = (40, 30, 25)
        cv2.putText(patch, "private window hidden", (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.0,
                    (200, 200, 200), 2, cv2.LINE_AA)
        img[t:b, l:r] = patch  # works on any array layout, in place
        for cl, ct, cr, cb in covers:  # windows on top of it stay visible
            cl, ct = max(cl - ox, l), max(ct - oy, t)
            cr, cb = min(cr - ox, r), min(cb - oy, b)
            if cr > cl and cb > ct:
                img[ct:cb, cl:cr] = before[ct - t:cb - t, cl - l:cr - l]
        n += 1
    return n


def screenshot_jpeg(max_width: int = 1280, quality: int = 70) -> bytes:
    """Whole screen, scaled down, for sending to Claude. Private windows are blacked out."""
    w, h = screen_size()
    img = grab(0, 0, w, h)
    redact(img)
    SHOT_SCALE[0] = 1.0
    if w > max_width:
        img = cv2.resize(img, (max_width, round(h * max_width / w)), interpolation=cv2.INTER_AREA)
        SHOT_SCALE[0] = w / max_width
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()


def save_screenshot() -> Path:
    w, h = screen_size()
    folder = Path(os.environ.get("USERPROFILE", ".")) / "Pictures" / "Screenshots"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / time.strftime("Screenshot %Y-%m-%d %H%M%S.png")
    cv2.imwrite(str(path), grab(0, 0, w, h))
    return path


# -- windows ----------------------------------------------------------------------
def window_title(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def process_name(hwnd) -> str:
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520)
        size = wt.DWORD(520)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower().removesuffix(".exe")
        return ""
    finally:
        kernel32.CloseHandle(h)


def frame_rect(hwnd):
    r = wt.RECT()
    if dwmapi.DwmGetWindowAttribute(wt.HWND(hwnd), 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


# -- OCR (Windows.Media.Ocr, offline) ------------------------------------------------
class Ocr:
    def __init__(self) -> None:
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter

        self._SoftwareBitmap, self._fmt, self._DataWriter = SoftwareBitmap, BitmapPixelFormat.BGRA8, DataWriter
        self.engine = OcrEngine.try_create_from_user_profile_languages()
        if self.engine is None:
            raise RuntimeError("no OCR language installed")
        self.max_dim = int(OcrEngine.max_image_dimension)
        self.loop = asyncio.new_event_loop()

    def words(self, bgr: np.ndarray) -> list[tuple[str, float, float, float, float]]:
        """Every word as (text, x, y, width, height). The picture must fit within max_dim."""
        h, w = bgr.shape[:2]
        writer = self._DataWriter()
        writer.write_bytes(np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)).tobytes())
        bitmap = self._SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), self._fmt, w, h)
        result = self.loop.run_until_complete(self.engine.recognize_async(bitmap))
        return [(wd.text, wd.bounding_rect.x, wd.bounding_rect.y, wd.bounding_rect.width, wd.bounding_rect.height)
                for line in result.lines for wd in line.words]

    def read(self, bgr: np.ndarray, origin: tuple[int, int] = (0, 0)) -> list[tuple[str, tuple[int, int, int, int]]]:
        """OCR lines as (text, (x, y, w, h)) in screen coordinates."""
        h, w = bgr.shape[:2]
        scale = 1.0
        if max(w, h) > self.max_dim:
            scale = self.max_dim / max(w, h)
            bgr = cv2.resize(bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
            h, w = bgr.shape[:2]
        bgra = np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA))
        writer = self._DataWriter()
        writer.write_bytes(bgra.tobytes())
        bitmap = self._SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), self._fmt, w, h)
        result = self.loop.run_until_complete(self.engine.recognize_async(bitmap))
        out = []
        ox, oy = origin
        for line in result.lines:
            words = list(line.words)
            if not words:
                continue
            xs = [wd.bounding_rect.x for wd in words]
            ys = [wd.bounding_rect.y for wd in words]
            x2 = [wd.bounding_rect.x + wd.bounding_rect.width for wd in words]
            y2 = [wd.bounding_rect.y + wd.bounding_rect.height for wd in words]
            x, y = min(xs) / scale + ox, min(ys) / scale + oy
            out.append((line.text, (int(x), int(y), int((max(x2) - min(xs)) / scale), int((max(y2) - min(ys)) / scale))))
        return out


# -- what kind of thing is on screen ----------------------------------------------------
_VIDEO_APPS = {"vlc", "mpc-hc", "mpc-hc64", "mpv", "potplayer", "potplayermini64", "wmplayer", "video.ui",
               "microsoft.media.player", "netflix", "primevideo", "obs64"}
_VIDEO_TITLES = re.compile(r"youtube|netflix|prime video|hotstar|jiocinema|twitch|crunchyroll|disney\+|"
                           r"\bwatch\b|episode|\bep\s?\d|season \d|movie|anime|\.mp4|\.mkv|trailer|bigg boss", re.I)
_MUSIC = re.compile(r"spotify|soundcloud|youtube music|apple music|gaana|jiosaavn|wynk", re.I)
_CODE_APPS = {"code", "devenv", "pycharm64", "idea64", "sublime_text", "notepad++", "cursor", "windsurf",
              "zed", "android studio", "studio64", "rider64", "webstorm64"}
_TERMINALS = {"windowsterminal", "cmd", "powershell", "pwsh", "wt", "conhost", "mintty", "alacritty", "wezterm-gui"}
_CHAT_APPS = {"whatsapp", "whatsapp.root", "discord", "telegram", "slack", "teams", "ms-teams", "signal"}
_CHAT_TITLES = re.compile(r"whatsapp|discord|telegram|messenger|instagram|slack|teams", re.I)
_BROWSERS = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc", "comet", "zen"}
_READING = re.compile(r"\.pdf|acrobat|word|docs\b|notion|medium|wikipedia|manga|chapter|article|onenote|kindle", re.I)
_GAME_APPS = {"steam", "epicgameslauncher", "javaw", "robloxplayerbeta", "minecraft"}
_WORRIED = re.compile(r"\b(error|exception|traceback|failed|failure|fatal|not responding|crash(ed)?|denied)\b", re.I)
_CHEER = re.compile(r"\b(congratulations|congrats|success(ful(ly)?)?|passed|you win|victory|completed|well done|goal!?)\b", re.I)


def classify(app: str, title: str, full: bool, motion_share: float) -> str:
    if full and motion_share > 0.3:
        return "video"
    if app in _VIDEO_APPS or (app in _BROWSERS and _VIDEO_TITLES.search(title)):
        return "video"
    if app == "spotify" or _MUSIC.search(title):
        return "music"
    if app in _CODE_APPS:
        return "code"
    if app in _TERMINALS:
        return "terminal"
    if app in _CHAT_APPS or _CHAT_TITLES.search(title):
        return "chat"
    if app in _GAME_APPS or full:
        return "game"
    if motion_share > 0.6:
        return "video"  # lots of sustained motion in the window: probably playing something
    if _READING.search(title) or app in {"acrord32", "acrobat", "winword", "sumatrapdf", "notepad"}:
        return "reading"
    if app in _BROWSERS:
        return "browsing"
    return "other"


@dataclass
class ScreenState:
    app: str = ""
    title: str = ""
    kind: str = "other"
    rect: tuple[int, int, int, int] | None = None
    full: bool = False
    motion: float = 0.0  # 0..1, how much of the window is changing right now
    focus: tuple[int, int] | None = None  # screen point where the action is
    cut_at: float = 0.0  # time of the last scene cut
    mood: str = ""  # "", worried, cheer
    mood_at: float = 0.0
    mood_text: str = ""
    lines: list = field(default_factory=list)  # OCR lines of the window in front
    since: float = 0.0  # when this window came to the front


class ScreenWatcher:
    def __init__(self, own_rects=lambda: [], activity_log: Path | None = None) -> None:
        self.own_rects = own_rects  # the mascot's own windows, masked out of motion
        self.activity_log = activity_log
        self.state = ScreenState()
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self._motion_hist: deque[float] = deque(maxlen=16)
        self._prev = None
        self._ocr_at = 0.0
        self._read = None  # the thumbnail when the text was last read, and when
        self._ident = None
        self._seen_moods: dict[str, float] = {}
        self.ocr: Ocr | None = None
        self._ocr_lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="screen", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def snapshot(self) -> ScreenState:
        with self.lock:
            s = self.state
            return ScreenState(**{k: getattr(s, k) for k in s.__dataclass_fields__})

    # -- on demand ---------------------------------------------------------------
    def read_screen(self, whole: bool = False) -> list[tuple[str, tuple[int, int, int, int]]]:
        """OCR the window in front (or the whole screen) right now."""
        if self.ocr is None:
            return []
        if whole:
            w, h = screen_size()
            l, t = 0, 0
        else:
            hwnd = user32.GetForegroundWindow()
            l, t, r, b = frame_rect(hwnd)
            sw, sh = screen_size()
            l, t, r, b = max(l, 0), max(t, 0), min(r, sw), min(b, sh)
            w, h = r - l, b - t
            if w < 50 or h < 50:
                l, t, (w, h) = 0, 0, screen_size()
        with self._ocr_lock:
            return self.ocr.read(grab(l, t, w, h), (l, t))

    def screen_text(self, limit: int = 2500) -> str:
        """All readable text on the whole screen right now, top to bottom (private windows blacked out)."""
        if self.ocr is None:
            return ""
        w, h = screen_size()
        img = grab(0, 0, w, h)
        redact(img)
        with self._ocr_lock:
            found = self.ocr.read(img, (0, 0))
        found.sort(key=lambda f: (f[1][1] // 12, f[1][0]))  # rows, then left to right
        return "\n".join(t for t, _ in found if t.strip())[:limit]

    def find_text(self, query: str):
        """Centre of the on-screen text that best matches query, or None."""
        q = re.sub(r"[^\w ]", "", query.lower()).strip()
        if not q:
            return None
        # the window in front first (that's almost always what's meant), then the whole screen
        for whole in (False, True):
            best = None
            for text, (x, y, w, h) in self.read_screen(whole=whole):
                t = re.sub(r"[^\w ]", "", text.lower()).strip()
                if len(q) <= 2 and t != q:
                    continue  # a single digit or letter must be the whole label, not part of a word
                if q in t:
                    score = len(q) / max(len(t), 1)  # prefer lines that are mostly the query
                    start = t.index(q)
                    # point at the matching words, not the middle of a long line
                    cx = x + w * (start + len(q) / 2) / max(len(t), 1)
                    if best is None or score > best[0]:
                        best = (score, (int(cx), y + h // 2))
            if best:
                return best[1]
        return None

    def text_excerpt(self, limit: int = 1500) -> str:
        with self.lock:
            lines = [t for t, _ in self.state.lines]
        return "\n".join(lines)[:limit]

    # -- background loop ----------------------------------------------------------------
    def _run(self) -> None:
        try:
            self.ocr = Ocr()
        except Exception as exc:
            log.warning("OCR unavailable: %s", exc)
        while not self._stop.is_set():
            t0 = time.monotonic()
            try:
                self._sample(t0)
            except Exception:
                log.exception("Screen sample failed")
            self._wait(t0 + self._gap())

    def _gap(self) -> float:
        """Seconds until the next look: often while a video or the picture moves, rarely when nothing does."""
        moving = any(m > 0.003 for m in list(self._motion_hist)[-6:])
        if not moving:
            return 2.0 if idle_seconds() > 60 else 1.0
        return 0.5 if config.LIGHT or self.state.kind not in ("video", "game") else 0.25

    def _wait(self, until: float) -> None:
        """Sleep until then, or until another window comes to the front (asking that costs nothing)."""
        front = user32.GetForegroundWindow()
        while (left := until - time.monotonic()) > 0 and not self._stop.wait(max(0.05, min(left, 0.25))):
            if user32.GetForegroundWindow() != front:
                return

    def _sample(self, now: float) -> None:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return
        app, title = process_name(hwnd), window_title(hwnd)
        if app in {"python", "pythonw"} and title in ("Claude Voice", "JuniperAI") or title.endswith(" — JuniperAI") \
                or app == "chrome" and title.startswith("Juniper's window"):
            return  # that's us
        sw, sh = screen_size()
        l, t, r, b = frame_rect(hwnd)
        full = l <= 0 and t <= 0 and r >= sw and b >= sh
        cl, ct, cr, cb = max(l, 0), max(t, 0), min(r, sw), min(b, sh)

        # motion: tiny grey thumbnails of the whole screen, diffed
        small = cv2.cvtColor(grab(0, 0, sw, sh, shrink=(160, 90)), cv2.COLOR_BGR2GRAY)
        sx, sy = 160 / sw, 90 / sh
        for (ml, mt, mr, mb) in self.own_rects():
            small[max(int(mt * sy) - 1, 0):int(mb * sy) + 2, max(int(ml * sx) - 1, 0):int(mr * sx) + 2] = 0
        motion, focus, cut = 0.0, None, False
        if self._prev is not None:
            diff = cv2.absdiff(small, self._prev)
            win = diff[int(ct * sy):max(int(cb * sy), int(ct * sy) + 1), int(cl * sx):max(int(cr * sx), int(cl * sx) + 1)]
            if win.size:
                changed = win > 18
                motion = float(changed.mean())
                cut = motion > 0.45 and float(win.mean()) > 35
                if changed.sum() >= 3:
                    ys, xs = np.nonzero(changed)
                    focus = (int((xs.mean() + int(cl * sx)) / sx), int((ys.mean() + int(ct * sy)) / sy))
        self._prev = small
        self._motion_hist.append(motion)
        share = sum(m > 0.02 for m in self._motion_hist) / len(self._motion_hist)
        kind = classify(app, title, full, share)

        changed_window = False
        ident = (int(hwnd), _steady(title))  # spinners/counters in titles don't count as a new window
        with self.lock:
            s = self.state
            if ident != self._ident:
                self._log_activity(s, now)
                s.app, s.since, s.lines = app, now, []
                self._ident = ident
                changed_window = True
            s.title = title
            s.kind, s.rect, s.full, s.motion = kind, (l, t, r, b), full, motion
            s.focus = focus if motion > 0.003 else None
            if cut:
                s.cut_at = now
        # OCR the window in front: soon after it changes, then every few seconds
        gap = 12.0 if kind in ("video", "game") else 5.0
        if self.ocr and not full and (changed_window and now - self._ocr_at > 1.0 or now - self._ocr_at > gap):
            self._ocr_at = now
            if not changed_window and self._read and now - self._read[1] < 30 and _same(small, self._read[0]):
                return  # nothing new to read
            self._read = small, now
            try:
                with self._ocr_lock:
                    lines = self.ocr.read(grab(cl, ct, cr - cl, cb - ct), (cl, ct)) if cr - cl > 50 and cb - ct > 50 else []
            except Exception:
                log.exception("OCR failed")
                lines = []
            mood, mood_text = self._mood(" \n".join(t for t, _ in lines), now)
            with self.lock:
                if self._ident == ident:
                    self.state.lines = lines
                    if mood:
                        self.state.mood, self.state.mood_at, self.state.mood_text = mood, now, mood_text

    def _mood(self, text: str, now: float) -> tuple[str, str]:
        for mood, rx in (("worried", _WORRIED), ("cheer", _CHEER)):
            m = rx.search(text)
            if m:
                word = m.group(0).lower()
                if now - self._seen_moods.get(word, -1e9) > 600:  # react to the same word at most every 10 min
                    self._seen_moods[word] = now
                    return mood, word
        return "", ""

    def _log_activity(self, s: ScreenState, now: float) -> None:
        if not self.activity_log or not s.app or now - s.since < 5:
            return
        entry = {"end": time.strftime("%Y-%m-%d %H:%M:%S"), "secs": round(now - s.since),
                 "app": s.app, "kind": s.kind, "title": s.title[:200]}
        try:
            with open(self.activity_log, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def summary_today(self) -> str:
        """Plain-words summary of today's activity log (local, no tokens)."""
        if not self.activity_log or not self.activity_log.exists():
            return "I haven't seen anything yet today."
        today = time.strftime("%Y-%m-%d")
        per_app: dict[str, float] = {}
        per_kind: dict[str, float] = {}
        for line in self.activity_log.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if e.get("end", "").startswith(today):
                per_app[e["app"]] = per_app.get(e["app"], 0) + e["secs"]
                per_kind[e["kind"]] = per_kind.get(e["kind"], 0) + e["secs"]
        if not per_app:
            return "I haven't seen anything yet today."
        top = sorted(per_app.items(), key=lambda kv: -kv[1])[:3]
        parts = [f"{_nice_app(a)} for {_dur(s)}" for a, s in top]
        msg = "Today you mostly used " + ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1] + "."
        if per_kind.get("video", 0) > 600:
            msg += f" About {_dur(per_kind['video'])} of that was watching videos."
        return msg


def _same(a: np.ndarray, b: np.ndarray) -> bool:
    """Do two thumbnails show the same screen? (0 = where the mascot stood: not compared)"""
    return int(cv2.absdiff(a, b)[(a > 0) & (b > 0)].max(initial=0)) <= 2


def _steady(title: str) -> str:
    return re.sub(r"\d+", "#", re.sub(r"^\W+", "", title))


def _nice_app(app: str) -> str:
    return {"msedge": "Edge", "chrome": "Chrome", "code": "VS Code", "windowsterminal": "the terminal",
            "explorer": "File Explorer", "whatsapp.root": "WhatsApp"}.get(app, app.capitalize())


def _dur(secs: float) -> str:
    m = round(secs / 60)
    if m < 1:
        return "under a minute"
    if m < 60:
        return f"{m} minute{'s' if m != 1 else ''}"
    h, m = divmod(m, 60)
    return f"{h} hour{'s' if h != 1 else ''}" + (f" {m} minutes" if m else "")


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def idle_seconds() -> float:
    """Seconds since the last keyboard or mouse input."""
    info = _LASTINPUTINFO(ctypes.sizeof(_LASTINPUTINFO), 0)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


_STATUS = {4: "playing", 5: "paused"}


def now_playing(timeout: float = 1.0) -> str:
    """What's playing in Windows' media controls (works even for DRM video that screenshots
    show as black), e.g. 'Watch Show S1 Episode 2 on JioHotstar (MSEdge, playing)'. '' if nothing."""
    try:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
    except ImportError:
        return ""

    async def go() -> str:
        found = []
        for s in (await Manager.request_async()).get_sessions():
            p = await s.try_get_media_properties_async()
            status = int(s.get_playback_info().playback_status)
            if p and p.title and status in _STATUS:
                bits = [p.title] + [b for b in (p.artist, p.album_title) if b]
                app = (s.source_app_user_model_id or "").split("!")[-1].removesuffix(".exe")
                found.append((status == 4, f"{' / '.join(bits)} ({app}, {_STATUS[status]})"))
        found.sort(reverse=True)  # playing first
        return found[0][1] if found else ""

    try:
        return asyncio.run(asyncio.wait_for(go(), timeout))
    except Exception:
        return ""
