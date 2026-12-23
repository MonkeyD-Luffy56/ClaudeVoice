"""Her own hands: working a window through Windows UI Automation (the accessibility layer screen readers use) and
messages sent to the window itself, so your mouse pointer, your clicks and which window has your keyboard stay yours.

What can't be done this way (a right-click, a drag, a game that only reads the real mouse) says so; nothing here falls
back to your mouse by itself (actions.py decides that, and only when you aren't using it)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger(__name__)
user32 = ctypes.windll.user32
_V = ctypes.c_void_p
user32.PostMessageW.argtypes = [_V, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
user32.WindowFromPoint.restype = _V
user32.GetAncestor.restype = _V
user32.GetAncestor.argtypes = [_V, ctypes.c_uint]
user32.GetForegroundWindow.restype = _V
user32.SetForegroundWindow.argtypes = [_V]

# UI Automation ids
_INVOKE, _SELECTION_ITEM, _VALUE, _SCROLL, _EXPAND, _TOGGLE, _LEGACY = 10000, 10010, 10002, 10004, 10005, 10015, 10018
_NAME, _CONTROL_TYPE = 30005, 30003
_TYPES = {50000: "button", 50002: "check box", 50003: "combo box", 50004: "text field", 50005: "link", 50006: "image",
          50007: "list item", 50011: "menu item", 50013: "radio button", 50019: "tab", 50020: "text", 50025: "group",
          50026: "thumb", 50030: "document", 50032: "window", 50033: "pane"}
_here = threading.local()
# UI Automation needs a thread of its own (COM in the multithreaded mode): a caller's thread may already be set up
# otherwise, and then calls into other apps can stall
_worker = ThreadPoolExecutor(1, thread_name_prefix="her-hands")


def _on_worker(fn):
    def wrapped(*args, **kwargs):
        try:
            done = _worker.submit(fn, *args, **kwargs).result(timeout=15)
            if done is None and fn.__name__ != "available":
                # browsers switch their pages' accessibility on when first asked, and answer with the bare window
                # until then: once more, a moment later
                time.sleep(0.4)
                done = _worker.submit(fn, *args, **kwargs).result(timeout=15)
            return done
        except Exception:
            log.exception("Her hands couldn't do %s", fn.__name__)
            return None
    wrapped.__name__, wrapped.__doc__ = fn.__name__, fn.__doc__
    return wrapped


@_on_worker
def available() -> bool:
    try:
        return _uia() is not None
    except Exception:
        log.exception("UI Automation isn't available")
        return False


def _uia():
    """One UI Automation client per thread (COM objects stay in the thread that made them)."""
    if getattr(_here, "uia", None) is None:
        import comtypes
        import comtypes.client

        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass  # this thread already has COM
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U

        _here.U = U
        _here.uia = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
    return _here.uia


def _at(x: int, y: int):
    uia = _uia()
    return uia.ElementFromPoint(wt.POINT(int(x), int(y)))


def _pattern(el, pid: int):
    U = _here.U
    iface = {_INVOKE: U.IUIAutomationInvokePattern, _TOGGLE: U.IUIAutomationTogglePattern,
             _SELECTION_ITEM: U.IUIAutomationSelectionItemPattern, _EXPAND: U.IUIAutomationExpandCollapsePattern,
             _LEGACY: U.IUIAutomationLegacyIAccessiblePattern, _VALUE: U.IUIAutomationValuePattern,
             _SCROLL: U.IUIAutomationScrollPattern}[pid]
    try:
        p = el.GetCurrentPattern(pid)
        return p.QueryInterface(iface) if p else None
    except Exception:
        return None


def _describe(el) -> str:
    try:
        name = (el.CurrentName or "").strip()
        kind = _TYPES.get(el.CurrentControlType, "control")
    except Exception:
        return "it"
    return f"{kind} {name[:60]!r}" if name else kind


def _parents(el, most: int = 6):
    walker = _uia().ControlViewWalker
    for _ in range(most + 1):
        if not el:
            return
        yield el
        try:
            el = walker.GetParentElement(el)
        except Exception:
            return


def window_at(x: int, y: int) -> int:
    """The top-level window at a point on the screen (what a screenshot shows there)."""
    h = user32.WindowFromPoint(wt.POINT(int(x), int(y)))
    return int(user32.GetAncestor(h, 2) or 0) if h else 0


def _keeping_focus(fn):
    """Some apps (Edge, for one) bring themselves to the front when pressed this way: give the window you were in its
    focus back straight away."""
    def wrapped(*args, **kwargs):
        mine = user32.GetForegroundWindow()
        try:
            return fn(*args, **kwargs)
        finally:
            if mine:
                for _ in range(6):
                    time.sleep(0.05)
                    if user32.GetForegroundWindow() != mine:
                        user32.SetForegroundWindow(mine)
    wrapped.__name__, wrapped.__doc__ = fn.__name__, fn.__doc__
    return wrapped


@_keeping_focus
@_on_worker
def press(x: int, y: int, refuse=None) -> str | None:
    """Press whatever is at this point of the screen the way a screen reader would: a button, link, tab, check box,
    menu, list item. None if nothing there can be pressed this way. refuse: a pattern for names never to press."""
    try:
        start = _at(x, y)
    except Exception:
        log.exception("UI Automation couldn't look at %s,%s", x, y)
        return None
    for el in _parents(start):
        if refuse is not None:
            try:
                name = el.CurrentName or ""
            except Exception:
                name = ""
            if refuse.search(name):
                return f"blocked: that's {_describe(el)}; sending, buying, deleting and the like stay with the user"
        if (p := _pattern(el, _INVOKE)):
            p.Invoke()
            return f"pressed {_describe(el)}"
        if (p := _pattern(el, _TOGGLE)):
            p.Toggle()
            return f"toggled {_describe(el)}"
        if (p := _pattern(el, _SELECTION_ITEM)):
            p.Select()
            return f"selected {_describe(el)}"
        if (p := _pattern(el, _EXPAND)):
            try:
                (p.Collapse if p.CurrentExpandCollapseState == 1 else p.Expand)()
                return f"opened {_describe(el)}"
            except Exception:
                pass
        if (p := _pattern(el, _LEGACY)):
            try:
                if (p.CurrentDefaultAction or "").strip():
                    p.DoDefaultAction()
                    return f"{p.CurrentDefaultAction.lower()} {_describe(el)}"
            except Exception:
                pass
    return None


@_keeping_focus
@_on_worker
def scroll(x: int, y: int, amount: int) -> str | None:
    """Scroll what's at this point (negative = down) by notches, without the mouse wheel."""
    try:
        start = _at(x, y)
    except Exception:
        return None
    for el in _parents(start, 12):
        if (p := _pattern(el, _SCROLL)):  # (Edge says "not scrollable" for things that scroll fine: just try)
            step = 4 if amount < 0 else 1  # small increment / small decrement
            try:
                for _ in range(min(abs(int(amount)), 30)):
                    p.Scroll(2, step)
            except Exception:
                continue
            return f"scrolled {_describe(el)} {'down' if amount < 0 else 'up'} {abs(int(amount))}"
    return None


@_keeping_focus
@_on_worker
def write(x: int, y: int, text: str) -> str | None:
    """Add text to the field at this point (keeps what's there). None if it isn't a field that takes text this way."""
    try:
        start = _at(x, y)
    except Exception:
        return None
    for el in _parents(start, 2):
        p = _pattern(el, _VALUE)
        if p and not p.CurrentIsReadOnly:
            try:
                p.SetValue((p.CurrentValue or "") + text)
            except Exception:
                continue
            return f"wrote into {_describe(el)}"
    return None


# -- keys, to one window, without taking your keyboard --------------------------------------------------------------
_VK = {"enter": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E,
       "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
       **{f"f{i}": 0x6F + i for i in range(1, 13)}}


def keys(hwnd: int, combo: str) -> str | None:
    """Single keys sent to one window (works for browsers: YouTube's k, j, l, f, m, arrows; many apps ignore keys sent
    this way). No ctrl/alt/win combinations: those need the real keyboard. None if it can't be sent like this."""
    sent = []
    for key in combo.lower().replace(" ", "").split(","):
        if not key or "+" in key and key != "+":
            return None
        vk = _VK.get(key) or (ord(key.upper()) if len(key) == 1 and key.isalnum() else None)
        if vk is None and len(key) != 1:
            return None
        scan = user32.MapVirtualKeyW(vk or 0, 0) if vk else 0
        down, up = 1 | (scan << 16), 1 | (scan << 16) | (3 << 30)
        if vk:
            user32.PostMessageW(_V(hwnd), 0x0100, vk, down)
        if len(key) == 1:
            user32.PostMessageW(_V(hwnd), 0x0102, ord(key), down)
        if vk:
            user32.PostMessageW(_V(hwnd), 0x0101, vk, up)
        sent.append(key)
    return f"sent {', '.join(sent)} to the window (its own keys; some apps ignore keys sent this way)" if sent else None
