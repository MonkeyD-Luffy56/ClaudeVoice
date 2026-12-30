"""The desk mascot as a little display for your cursor.

tools/desk-display/install.ps1 adds a virtual monitor (the signed Virtual Display Driver) 480 x 240: the desk
mascot's two round screens side by side, the left screen then the right. Windows lets the cursor go onto it like
any second monitor; nothing of Windows itself is shown there, only the cursor (the board draws it over its
eyes) and, when Juniper opens a tab, the page on the left screen. A window that ends up on it, where you
couldn't see it, is moved back to your main screen.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os

DRIVER = "Virtual Display Driver"
WIDTH, HEIGHT = 480, 240
SCREEN = 240


class _DD(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("DeviceName", wt.WCHAR * 32), ("DeviceString", wt.WCHAR * 128),
                ("StateFlags", wt.DWORD), ("DeviceID", wt.WCHAR * 128), ("DeviceKey", wt.WCHAR * 128)]


class _DEVMODE(ctypes.Structure):
    _fields_ = [("dmDeviceName", wt.WCHAR * 32), ("dmSpecVersion", wt.WORD), ("dmDriverVersion", wt.WORD),
                ("dmSize", wt.WORD), ("dmDriverExtra", wt.WORD), ("dmFields", wt.DWORD), ("x", ctypes.c_long),
                ("y", ctypes.c_long), ("dmDisplayOrientation", wt.DWORD), ("dmDisplayFixedOutput", wt.DWORD),
                ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
                ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short), ("dmFormName", wt.WCHAR * 32),
                ("dmLogPixels", wt.WORD), ("dmBitsPerPel", wt.DWORD), ("dmPelsWidth", wt.DWORD),
                ("dmPelsHeight", wt.DWORD), ("dmDisplayFlags", wt.DWORD), ("dmDisplayFrequency", wt.DWORD),
                ("rest", wt.DWORD * 8)]


def find_rect() -> tuple[int, int, int, int] | None:
    """The desk display's rectangle (left, top, right, bottom) in physical pixels, or None if it isn't on."""
    u = ctypes.windll.user32
    i = 0
    while True:
        d = _DD()
        d.cb = ctypes.sizeof(_DD)
        if not u.EnumDisplayDevicesW(None, i, ctypes.byref(d), 0):
            return None
        i += 1
        if DRIVER not in d.DeviceString or not d.StateFlags & 1:  # 1: part of the desktop
            continue
        m = _DEVMODE()
        m.dmSize = ctypes.sizeof(_DEVMODE)
        if u.EnumDisplaySettingsW(d.DeviceName, -1, ctypes.byref(m)) and m.dmPelsWidth:
            return m.x, m.y, m.x + m.dmPelsWidth, m.y + m.dmPelsHeight


def physical_cursor() -> tuple[int, int] | None:
    p = wt.POINT()
    if ctypes.windll.user32.GetPhysicalCursorPos(ctypes.byref(p)):
        return p.x, p.y
    return None


def on_screens(pos, rect) -> tuple[int, int, int] | None:
    """(screen 0/1, x, y on it) for a point on the desk display, else None."""
    if pos is None or rect is None:
        return None
    x, y = pos[0] - rect[0], pos[1] - rect[1]
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    if not (0 <= x < w and 0 <= y < h):
        return None
    x, y = x * WIDTH // max(1, w), y * HEIGHT // max(1, h)  # (if it was set to another size)
    s = 0 if x < SCREEN else 1
    return s, x - s * SCREEN, y


class DeskDisplay:
    """Watches where the cursor is (a few times a second when it's away, every pass when it's on the screens)."""

    def __init__(self, rect_fn=find_rect, cursor_fn=physical_cursor, clock=None) -> None:
        import time

        self.rect_fn, self.cursor_fn, self.clock = rect_fn, cursor_fn, clock or time.monotonic
        self.rect, self.rect_at = None, -1e9
        self.rescued_at = -1e9

    def area(self) -> tuple[int, int, int, int] | None:
        now = self.clock()
        if now - self.rect_at > 3:  # it can be switched off or moved in Settings
            self.rect_at, self.rect = now, self.rect_fn()
        return self.rect

    def cursor(self) -> tuple[int, int, int] | None:
        return on_screens(self.cursor_fn(), self.area())

    def rescue_windows(self, mine: set[int] | None = None) -> int:
        """Move ordinary windows that are on the desk display back to the main screen; how many were moved."""
        now = self.clock()
        rect = self.area()
        if rect is None or now - self.rescued_at < 2:
            return 0
        self.rescued_at = now
        u = ctypes.windll.user32
        moved = []
        me = os.getpid()

        @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        def each(hwnd, _):
            if not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd) or u.GetWindow(hwnd, 4):  # 4: has an owner
                return True
            pid = wt.DWORD()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == me or (mine and hwnd in mine):
                return True
            if not u.GetWindowLongW(hwnd, -16) & 0x00C00000:  # no title bar: not an ordinary window
                return True
            r = wt.RECT()
            u.GetWindowRect(hwnd, ctypes.byref(r))
            cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
            if rect[0] <= cx < rect[2] and rect[1] <= cy < rect[3]:
                moved.append((hwnd, r.right - r.left, r.bottom - r.top))
            return True

        u.EnumWindows(each, 0)
        main_w, main_h = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        for hwnd, w, h in moved:
            if u.IsZoomed(hwnd):
                u.ShowWindow(hwnd, 9)  # restore first, so it can move
            u.SetWindowPos(hwnd, None, max(0, (main_w - w) // 2), max(0, (main_h - h) // 2), 0, 0,
                           0x0001 | 0x0004 | 0x0010)  # no size change, no z-order change, don't activate
        return len(moved)
