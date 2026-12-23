"""How strong this PC is, to pick Full or Light mode (config.LIGHT). `python -m claude_voice.perf` prints the pick."""

from __future__ import annotations

import ctypes
import os
from functools import lru_cache


class _Memory(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + \
               [(n, ctypes.c_uint64) for n in ("total", "free", "page", "page_free", "virt", "virt_free", "ext")]


@lru_cache
def ram_gb() -> float:
    m = _Memory(length=ctypes.sizeof(_Memory))
    return m.total / 2**30 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else 8.0


def ram_free() -> float:
    """GB of memory nobody is using at this moment."""
    m = _Memory(length=ctypes.sizeof(_Memory))
    return m.free / 2**30 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else 0.0


@lru_cache
def cores() -> int:
    """Real processor cores (not counting hyper-threads)."""
    get, size = ctypes.windll.kernel32.GetLogicalProcessorInformation, ctypes.c_uint32(0)
    get(None, ctypes.byref(size))
    buf = (ctypes.c_uint64 * (size.value // 8))()  # entries of 32 bytes: mask, relationship, details
    if not size.value or not get(buf, ctypes.byref(size)):
        return max(1, (os.cpu_count() or 4) // 2)
    return max(1, sum(buf[i + 1] & 0xFFFFFFFF == 0 for i in range(0, len(buf), 4)))


@lru_cache
def nvidia() -> bool:
    return os.path.exists(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvcuda.dll"))


def weak() -> bool:
    """Too little memory, or too few cores to run the speech models and the offline voice in time."""
    return ram_gb() < 9 or (os.cpu_count() or 4) <= 4 or (cores() < 6 and not nvidia())


def threads() -> int:
    """Threads for a speech model: more than the real cores only makes them wait for each other."""
    return min(8, max(cores(), min(4, os.cpu_count() or 4)))


if __name__ == "__main__":
    from . import config

    print("light" if config.LIGHT else "full")
