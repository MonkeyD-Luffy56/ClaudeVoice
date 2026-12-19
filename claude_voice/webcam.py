"""Keeps the webcam at full speed in dim rooms.

Many webcams have "low light compensation": in a dim room they slow down to 10-20 pictures a second for a
brighter one. That smears a moving hand, so pinches get lost. This reads and changes that one setting
through DirectShow, which OpenCV can't do. Windows remembers it for the camera, so put it back afterwards.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import uuid

log = logging.getLogger(__name__)
_ole = ctypes.OleDLL("ole32")
_LOW_LIGHT = 19  # KSPROPERTY_CAMERACONTROL_AUTO_EXPOSURE_PRIORITY: 1 = may slow down, 0 = keep the frame rate


def _guid(text: str):
    return (ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le)


_DEV_ENUM = _guid("62BE5D10-60EB-11d0-BD3B-00A0C911CE86")
_I_DEV_ENUM = _guid("29840822-5B84-11D0-BD3B-00A0C911CE86")
_VIDEO_IN = _guid("860BB310-5D01-11d0-BD3B-00A0C911CE86")
_I_FILTER = _guid("56a86895-0ad4-11ce-b03a-0020af0ba770")
_I_CONTROL = _guid("C6E13370-30AC-11d0-A18C-00A0C9118956")


def _call(obj, slot: int, *args, types=()) -> int:
    """Call a COM method by its place in the object's table."""
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[slot])(obj, *args)


def low_light(index: int, value: int | None = None) -> int | None:
    """The camera's low light setting before this call (None if it has none); changes it if value is given."""
    P, out = ctypes.c_void_p, ctypes.byref
    held: list[ctypes.c_void_p] = []

    def new() -> ctypes.c_void_p:
        held.append(P())
        return held[-1]

    started = ctypes.windll.ole32.CoInitializeEx(None, 0) in (0, 1)
    try:
        maker, cameras = new(), new()
        _ole.CoCreateInstance(out(_DEV_ENUM), None, 1, out(_I_DEV_ENUM), out(maker))
        if _call(maker, 3, out(_VIDEO_IN), out(cameras), 0, types=(P, P, wt.DWORD)) != 0:
            return None
        for _ in range(index + 1):  # the same order OpenCV's DirectShow numbers them in
            camera = new()
            if _call(cameras, 3, 1, out(camera), None, types=(wt.ULONG, P, P)) != 0:
                return None
        source, control = new(), new()
        if _call(camera, 8, None, None, out(_I_FILTER), out(source), types=(P, P, P, P)) != 0 \
                or _call(source, 0, out(_I_CONTROL), out(control), types=(P, P)) != 0:
            return None
        now, flags = ctypes.c_long(), ctypes.c_long()
        if _call(control, 5, _LOW_LIGHT, out(now), out(flags), types=(ctypes.c_long, P, P)) != 0:
            return None
        if value is not None and value != now.value:
            if _call(control, 4, _LOW_LIGHT, value, 2, types=(ctypes.c_long,) * 3) != 0:
                return None
        return now.value
    except OSError:
        log.debug("Reading the camera's low light setting failed", exc_info=True)
        return None
    finally:
        for obj in reversed(held):
            if obj.value:
                _call(obj, 2)  # Release
        if started:
            _ole.CoUninitialize()
