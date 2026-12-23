"""Are you at the PC? Only from local signals: how long since the last key or mouse input, whether the PC is
locked, and whether a full-screen program is in front. Never the webcam or the microphone.

States, with some hysteresis so one quiet minute doesn't count as leaving:
- "active": input within the last minute;
- "idle": no input for 1 to 5 minutes (you're reading, thinking, watching something);
- "away": no input for 5 minutes, seen twice at least 10 s apart, or the PC is locked;
- "returning": input again after being away; lasts 2 minutes, a time not to interrupt you in.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
import time

from .screen import idle_seconds

ACTIVE, IDLE, AWAY, RETURNING = "active", "idle", "away", "returning"
AWAY_AFTER, IDLE_AFTER, BACK_FOR = 300.0, 60.0, 120.0
_SHELL = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def locked() -> bool:
    """Is the PC locked (or on the sign-in screen)? The input desktop then isn't the user's."""
    user32 = ctypes.windll.user32
    desk = user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
    if not desk:
        return True
    try:
        return not user32.SwitchDesktop(desk)
    finally:
        user32.CloseDesktop(desk)


def full_screen(skip: set[int] = frozenset()) -> bool:
    """Is the program in front covering its whole screen (a game, a film, a presentation)? Desktop and taskbar don't count."""
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd or hwnd in skip:
        return False
    name = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, name, 64)
    if name.value in _SHELL:
        return False
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))

    class _Info(ctypes.Structure):
        _fields_ = [("size", wt.DWORD), ("monitor", wt.RECT), ("work", wt.RECT), ("flags", wt.DWORD)]

    info = _Info(size=ctypes.sizeof(_Info))
    mon = user32.MonitorFromWindow(hwnd, 2)
    if not mon or not user32.GetMonitorInfoW(mon, ctypes.byref(info)):
        return False
    m = info.monitor
    return rect.left <= m.left and rect.top <= m.top and rect.right >= m.right and rect.bottom >= m.bottom


class Presence:
    def __init__(self, idle=idle_seconds, is_locked=locked, clock=time.monotonic) -> None:
        self._idle, self._locked, self._clock = idle, is_locked, clock
        self.state, self.since = ACTIVE, clock()
        self._quiet_seen = 0.0  # when 5 quiet minutes were first seen
        self._lock = threading.Lock()

    def update(self) -> str:
        with self._lock:
            now, idle = self._clock(), self._idle()
            gone = idle >= AWAY_AFTER or self._locked()
            if self.state == AWAY:
                if not gone and idle < 5:
                    self._set(RETURNING, now)
            elif gone:
                if not self._quiet_seen:
                    self._quiet_seen = now
                elif now - self._quiet_seen >= 10:
                    self._set(AWAY, now)
            else:
                self._quiet_seen = 0.0
                if self.state == RETURNING and now - self.since < BACK_FOR:
                    pass
                elif idle < IDLE_AFTER:
                    self._set(ACTIVE, now)
                elif self.state != IDLE and now - self.since >= 20:  # no flapping between active and idle
                    self._set(IDLE, now)
            return self.state

    def _set(self, state: str, now: float) -> None:
        if state != self.state:
            self.state, self.since = state, now
        if state == RETURNING:
            self._quiet_seen = 0.0

    def away(self) -> bool:
        return self.update() == AWAY

    def here(self) -> bool:
        return self.update() != AWAY
