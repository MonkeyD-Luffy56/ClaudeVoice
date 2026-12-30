"""Juniper on the desk mascot: an Arduino UNO R4 WiFi with two round eye screens (DeskMascotTwin.ino).

The board takes one-line commands over its USB cable, the same ones its Bluetooth phone page sends,
so the phone and Juniper work at once. Its eyes follow her: thinking, talking (with her voice level),
listening, asleep, her moods, and what she says typed as subtitles.

Juniper only writes to a board with the UNO R4 WiFi's USB id that answers "J?" with "DESKMASCOT JUNIPER":
another sketch on the board, or any other serial device, is left alone after that one question. She lets
go of the port while the Arduino IDE compiles or uploads (so Upload keeps working) and whenever writing
fails, and looks again a little later. Turn it off with CLAUDE_VOICE_DESK_MASCOT=0.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import queue
import re
import threading
import time

log = logging.getLogger(__name__)

USB_ID = "VID_2341&PID_1002&MI_00"  # Arduino UNO R4 WiFi, its serial interface
HELLO = b"DESKMASCOT JUNIPER"
# While any of these run, the IDE is compiling or uploading and needs the port to itself.
BUILD_TOOLS = frozenset({"arm-none-eabi-gcc.exe", "arm-none-eabi-g++.exe", "arm-none-eabi-ld.exe", "bossac.exe",
                         "dfu-util.exe", "espflash.exe", "arduino-fwuploader.exe", "avrdude.exe"})
REFRESH = 4.0  # lasting states are said again this often (the board drops them after 8 s without)
MOODS = {"happy": "h", "amused": "h", "playful": "h", "calm": "h", "excited": "e", "proud": "e", "curious": "c",
         "analysing": "c", "surprised": "w", "confused": "q", "love": "v", "affectionate": "v", "nervous": "f",
         "scared": "f", "worried": "f"}
ACTIVITY = {"dizzy": "d", "dance": "e", "celebrate": "e", "lookaround": "c", "edgepeek": "c", "wave": "h"}


# -- finding the board --------------------------------------------------------
def find_ports() -> list[str]:
    """COM ports of UNO R4 WiFi boards plugged in right now."""
    import winreg

    present = set()
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM") as k:
            for i in range(winreg.QueryInfoKey(k)[1]):
                present.add(str(winreg.EnumValue(k, i)[1]).upper())
    except OSError:
        return []
    found = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Enum\USB\{USB_ID}") as k:
            for i in range(winreg.QueryInfoKey(k)[0]):
                try:
                    with winreg.OpenKey(k, winreg.EnumKey(k, i) + r"\Device Parameters") as d:
                        name = str(winreg.QueryValueEx(d, "PortName")[0]).upper()
                except OSError:
                    continue
                if name in present and name not in found:
                    found.append(name)
    except OSError:
        pass
    return found


class _ENTRY(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


def _k32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = k.CreateFileW.restype = wt.HANDLE
    k.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    for f in ("GetCommState", "SetCommState", "SetCommTimeouts", "PurgeComm", "CloseHandle",
              "Process32FirstW", "Process32NextW", "WriteFile", "ReadFile"):
        getattr(k, f).restype = wt.BOOL
    return k


_INVALID = wt.HANDLE(-1).value


def building(names=BUILD_TOOLS) -> bool:
    """Is the Arduino IDE (or its command line) compiling or uploading right now?"""
    k = _k32()
    snap = k.CreateToolhelp32Snapshot(2, 0)  # all processes
    if not snap or snap == _INVALID:
        return False
    try:
        e = _ENTRY()
        e.dwSize = ctypes.sizeof(_ENTRY)
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.szExeFile.lower() in names:
                return True
            ok = k.Process32NextW(snap, ctypes.byref(e))
        return False
    finally:
        k.CloseHandle(snap)


# -- the serial port, with nothing but Windows --------------------------------
class _DCB(ctypes.Structure):
    _fields_ = [("DCBlength", wt.DWORD), ("BaudRate", wt.DWORD), ("flags", wt.DWORD), ("wReserved", wt.WORD),
                ("XonLim", wt.WORD), ("XoffLim", wt.WORD), ("ByteSize", wt.BYTE), ("Parity", wt.BYTE),
                ("StopBits", wt.BYTE), ("XonChar", ctypes.c_char), ("XoffChar", ctypes.c_char),
                ("ErrorChar", ctypes.c_char), ("EofChar", ctypes.c_char), ("EvtChar", ctypes.c_char),
                ("wReserved1", wt.WORD)]


class _TIMEOUTS(ctypes.Structure):
    _fields_ = [(n, wt.DWORD) for n in ("ReadIntervalTimeout", "ReadTotalTimeoutMultiplier", "ReadTotalTimeoutConstant",
                                        "WriteTotalTimeoutMultiplier", "WriteTotalTimeoutConstant")]


class SerialPort:
    """A COM port at 115200 baud: reads never wait, a write gives up after half a second."""

    def __init__(self, name: str) -> None:
        self.name, self.k = name, _k32()
        h = self.k.CreateFileW("\\\\.\\" + name, 0xC0000000, 0, None, 3, 0, None)  # read+write, not shared, existing
        if not h or h == _INVALID:
            raise OSError(ctypes.get_last_error(), f"{name} is busy or gone")
        self.h = h
        try:
            dcb = _DCB()
            dcb.DCBlength = ctypes.sizeof(_DCB)
            if not self.k.GetCommState(h, ctypes.byref(dcb)):
                raise OSError(ctypes.get_last_error(), "GetCommState")
            dcb.BaudRate, dcb.ByteSize, dcb.Parity, dcb.StopBits = 115200, 8, 0, 0
            dcb.flags = 1 | (1 << 4) | (1 << 12)  # binary, DTR on, RTS on; no flow control
            if not self.k.SetCommState(h, ctypes.byref(dcb)):
                raise OSError(ctypes.get_last_error(), "SetCommState")
            t = _TIMEOUTS(0xFFFFFFFF, 0, 0, 0, 500)
            if not self.k.SetCommTimeouts(h, ctypes.byref(t)):
                raise OSError(ctypes.get_last_error(), "SetCommTimeouts")
            self.k.PurgeComm(h, 0x0008)  # drop whatever was waiting to be read
        except Exception:
            self.close()
            raise

    def write(self, data: bytes) -> None:
        n = wt.DWORD()
        if not self.k.WriteFile(self.h, data, len(data), ctypes.byref(n), None) or n.value != len(data):
            raise OSError(ctypes.get_last_error(), "write failed")

    def read(self) -> bytes:
        buf, n = ctypes.create_string_buffer(1024), wt.DWORD()
        if not self.k.ReadFile(self.h, buf, 1024, ctypes.byref(n), None):
            raise OSError(ctypes.get_last_error(), "read failed")
        return buf.raw[:n.value]

    def close(self) -> None:
        if getattr(self, "h", None):
            self.k.CloseHandle(self.h)
            self.h = None


def screen_text(text: str, most: int = 70) -> str:
    """What fits the board's subtitle: plain ASCII, one line, at most `most` characters."""
    t = text.translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"', 0x2013: "-", 0x2014: "-", 0x2026: "..."})
    t = re.sub(r"\s+", " ", re.sub(r"[^\x20-\x7e\s]", "", t)).strip()
    return t if len(t) <= most else t[:most - 3].rstrip() + "..."


# -- the link -----------------------------------------------------------------
class DeskBuddy:
    """Keeps the desk mascot's eyes in step with Juniper. state() gives her astate, activity, emotion and the
    loudness of her voice (0-1 or None); on_event gets the assistant's events. Everything runs on its own thread."""

    def __init__(self, state, open_port=SerialPort, ports=find_ports, is_building=building, clock=time.monotonic,
                 pause=time.sleep) -> None:
        self.state, self.open_port, self.ports, self.is_building = state, open_port, ports, is_building
        self.clock, self.pause = clock, pause
        self.events: queue.Queue = queue.Queue()
        self.port = None
        self.fps: float | None = None  # the board's frame rate, as it reports it
        self.wait_until = 0.0  # don't look for the board again before this
        self.quiet: dict[str, float] = {}  # ports that didn't answer, until when they're left alone
        self.build_at = -1e9  # when a compile or upload was last seen
        self.built_checked = -1e9
        self.held, self.held_at, self.level_at = "", -1e9, -1e9
        self.activity, self.emotion = "idle", "neutral"
        self.inbox = b""
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None

    @property
    def linked(self) -> bool:
        return self.port is not None

    def on_event(self, kind: str, data: str = "") -> None:
        if kind in ("speaking", "mood", "speech_done"):
            self.events.put((kind, data))

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, name="desk-mascot", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self.thread is not None:
            self.thread.join(2)
        self._let_go(goodbye=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:
                log.exception("Desk mascot link")
                self._let_go()
                self.wait_until = self.clock() + 30
            self._stop.wait(0.12 if self.port else 1.0)

    # one pass: tests call this directly
    def step(self) -> None:
        now = self.clock()
        if now - self.built_checked > 0.5:
            self.built_checked = now
            if self.is_building():
                self.build_at = now
        if now - self.build_at < 8:  # the IDE is compiling or uploading: hands off the port
            if self.port:
                log.info("Arduino IDE is building: letting go of the desk mascot's port")
                self._let_go(goodbye=True)
            return
        if self.port is None:
            if now >= self.wait_until:
                self._find(now)
            return
        try:
            self._read()
            self._send_state(now)
        except OSError as exc:
            log.info("Desk mascot link lost (%s)", exc)
            self._let_go()
            self.wait_until = now + 5

    def _find(self, now: float) -> None:
        self.wait_until = now + 10
        for name in self.ports():
            if self.quiet.get(name, 0) > now:
                continue
            try:
                port = self.open_port(name)
            except OSError:
                continue  # in use (the IDE's Serial Monitor, say): try again later
            if self._hello(port):
                self.port, self.held, self.held_at = port, "", -1e9
                self.activity, self.emotion = "idle", "neutral"
                log.info("Desk mascot linked on %s", name)
                while not self.events.empty():  # old news
                    self.events.get_nowait()
                return
            port.close()
            self.quiet[name] = now + 60  # another sketch on it: leave it alone for a minute
            log.info("%s didn't answer as the desk mascot; leaving it alone for now", name)

    def _hello(self, port) -> bool:
        """Ask who it is for up to 6 s (opening the port may restart the board)."""
        got = b""
        for i in range(24):
            if self._stop.is_set():
                return False
            if i % 2 == 0:
                try:
                    port.write(b"J?\n")
                except OSError:
                    return False
            self.pause(0.25)
            try:
                got = (got + port.read())[-512:]
            except OSError:
                return False
            if HELLO in got:
                return True
        return False

    def _read(self) -> None:
        self.inbox = (self.inbox + self.port.read())[-512:]
        *lines, self.inbox = self.inbox.split(b"\n")
        for line in lines:
            if m := re.match(rb"fps: ([\d.]+)", line.strip()):
                first = self.fps is None
                self.fps = float(m.group(1))
                if first:
                    log.info("Desk mascot draws at %.1f fps", self.fps)

    def _send(self, *lines: str) -> None:
        self.port.write("".join(line + "\n" for line in lines).encode("ascii", "replace"))

    def _send_state(self, now: float) -> None:
        try:
            s = self.state() or {}
            self.last_state = s
        except Exception:  # read from another thread: a moment's clash, use the last one
            s = getattr(self, "last_state", {})
        while not self.events.empty():
            kind, data = self.events.get_nowait()
            if kind == "speaking" and (t := screen_text(str(data))):
                self._send("X", *("W" + t[i:i + 19] for i in range(0, len(t), 19)), "Y")
            elif kind == "mood":
                self.emotion = str(data or "neutral")
                if self.emotion in MOODS:
                    self._send("J" + MOODS[self.emotion])
            elif kind == "speech_done" and self.emotion in MOODS:
                self._send("J" + MOODS[self.emotion])  # the feeling shows again once she's finished
        activity = str(s.get("activity") or "idle")
        if activity != self.activity:
            self.activity = activity
            if activity in ACTIVITY:
                self._send("J" + ACTIVITY[activity])
        astate = s.get("astate")
        if astate == "thinking":
            want = "t"
        elif astate == "listening":
            want = "n"
        elif astate == "speaking":
            loud = s.get("loud")
            want = "s" + (str(max(0, min(9, round(loud * 12)))) if loud is not None else "")
        elif activity == "sleep":
            want = "z"
        else:
            want = "i"
        changed = want != self.held
        if want.startswith("s") and self.held.startswith("s"):
            changed = changed and now - self.level_at > 0.12  # her voice level, a few times a second
        if changed or now - self.held_at > REFRESH:
            self._send("J" + want)
            self.held, self.held_at = want, now
            if want.startswith("s"):
                self.level_at = now

    def _let_go(self, goodbye: bool = False) -> None:
        port, self.port = self.port, None
        if port is None:
            return
        if goodbye:
            try:
                port.write(b"J0\n")
            except OSError:
                pass
        port.close()
