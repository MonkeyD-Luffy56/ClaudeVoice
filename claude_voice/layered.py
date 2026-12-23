"""Shows a picture with soft (per-pixel) transparency in a window, moving and repainting it in one step.

Tk can only make one colour see-through, which leaves jagged edges, and it moves a window and repaints it
separately, which shimmers. UpdateLayeredWindow does both at once. Clicks on see-through pixels pass to
whatever is behind, as before.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt

import numpy as np

_user = ctypes.WinDLL("user32", use_last_error=True)  # own copies, so our argtypes don't affect other modules
_gdi = ctypes.WinDLL("gdi32", use_last_error=True)


class _Blend(ctypes.Structure):
    _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte), ("fmt", ctypes.c_ubyte)]


class _Header(ctypes.Structure):
    _fields_ = [("size", wt.DWORD), ("w", wt.LONG), ("h", wt.LONG), ("planes", wt.WORD), ("bits", wt.WORD),
                ("comp", wt.DWORD), ("image", wt.DWORD), ("xppm", wt.LONG), ("yppm", wt.LONG), ("used", wt.DWORD),
                ("important", wt.DWORD)]


_user.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
_user.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, wt.LONG]
_user.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.POINTER(wt.POINT), ctypes.POINTER(wt.SIZE), wt.HDC,
                                      ctypes.POINTER(wt.POINT), wt.DWORD, ctypes.POINTER(_Blend), wt.DWORD]
_gdi.CreateCompatibleDC.argtypes, _gdi.CreateCompatibleDC.restype = [wt.HDC], wt.HDC
_gdi.CreateDIBSection.argtypes = [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p), wt.HANDLE,
                                  wt.DWORD]
_gdi.CreateDIBSection.restype = wt.HBITMAP
_gdi.SelectObject.argtypes, _gdi.SelectObject.restype = [wt.HDC, wt.HGDIOBJ], wt.HGDIOBJ
_gdi.DeleteObject.argtypes = [wt.HGDIOBJ]
_gdi.DeleteDC.argtypes = [wt.HDC]

_EXSTYLE, _LAYERED, _ULW_ALPHA = -20, 0x00080000, 2


class LayeredWindow:
    def __init__(self, hwnd: int) -> None:
        self.hwnd = hwnd
        self.dc = _gdi.CreateCompatibleDC(None)
        self.bitmap = None
        self.size = (0, 0)
        self.pixels: np.ndarray | None = None
        self._blend = _Blend(0, 0, 255, 1)  # AC_SRC_OVER with per-pixel alpha
        self._style()

    def _style(self, fresh: bool = False) -> None:
        ex = _user.GetWindowLongW(self.hwnd, _EXSTYLE)
        if fresh and ex & _LAYERED:  # forget any single-colour transparency set before
            _user.SetWindowLongW(self.hwnd, _EXSTYLE, ex & ~_LAYERED)
        _user.SetWindowLongW(self.hwnd, _EXSTYLE, ex | _LAYERED)

    def _resize(self, w: int, h: int) -> None:
        head = _Header(ctypes.sizeof(_Header), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)  # negative height = top row first
        bits = ctypes.c_void_p()
        bitmap = _gdi.CreateDIBSection(self.dc, ctypes.byref(head), 0, ctypes.byref(bits), None, 0)
        if not bitmap:
            raise ctypes.WinError(ctypes.get_last_error())
        _gdi.SelectObject(self.dc, bitmap)
        if self.bitmap:
            _gdi.DeleteObject(self.bitmap)
        self.bitmap, self.size = bitmap, (w, h)
        self.pixels = np.ctypeslib.as_array(ctypes.cast(bits, ctypes.POINTER(ctypes.c_ubyte)), (h, w, 4))

    def release(self) -> None:
        """Give the picture's memory back (the next show() makes a new one)."""
        if self.bitmap:
            _gdi.DeleteDC(self.dc)
            _gdi.DeleteObject(self.bitmap)
            self.dc, self.bitmap, self.size, self.pixels = _gdi.CreateCompatibleDC(None), None, (0, 0), None

    def show(self, image: np.ndarray | None, x: int, y: int) -> bool:
        """Move to (x, y) and show a premultiplied BGRA image (None = same picture as before)."""
        if image is not None:
            h, w = image.shape[:2]
            if (w, h) != self.size:
                self._resize(w, h)
            self.pixels[:] = image
        for fresh in (False, True):
            if _user.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(wt.POINT(x, y)),
                                         ctypes.byref(wt.SIZE(*self.size)), self.dc, ctypes.byref(wt.POINT(0, 0)), 0,
                                         ctypes.byref(self._blend), _ULW_ALPHA):
                return True
            if not fresh:
                self._style(fresh=True)
        return False
