"""Juniper on the desk mascot: an Arduino UNO R4 WiFi with two round eye screens (DeskMascotTwin.ino).

The board takes one-line commands over its USB cable, the same ones its Bluetooth phone page sends,
so the phone and Juniper work at once. Its eyes follow her: thinking, talking (with her voice level),
listening, asleep, her moods, and what she says typed as subtitles; its eyes follow her round the screen.

It also carries the phone page's chat: the page sends the text to the board over Bluetooth, the board passes
it on here, and Claude answers as Juniper (the same as the phone app's chat, on your own plan). The page has to
send the 6-digit code shown on the board's eyes (desk_code.txt), five wrong codes lock it for ten minutes, and
anything she'd ask a yes for gets a no from there.

Its screens can also show a video (sound on the PC) or Juniper herself, hopping off the PC screen to walk across
its two eyes (deskshow.py): frames go over the same cable or Wi-Fi, one at a time as the board draws them. And
while you talk, its eyes widen with your voice (only the loudness is sent, never sound).

With Wi-Fi set in its sketch the board takes the same lines on TCP port 8766 instead: it's looked for among the
devices on this PC's mobile hotspot (192.168.137.x) and at CLAUDE_VOICE_DESK_MASCOT_HOST.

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
import secrets
import select
import socket
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

log = logging.getLogger(__name__)

USB_IDS = ("VID_2341&PID_1002&MI_00", "VID_2341&PID_1002&MI_01", "VID_2341&PID_1002")  # Arduino UNO R4 WiFi
# (which interface carries the serial port differs between PCs and drivers: all are looked at)
HELLO = b"DESKMASCOT JUNIPER"
# While any of these run, the IDE is compiling or uploading and needs the port to itself.
BUILD_TOOLS = frozenset({"arm-none-eabi-gcc.exe", "arm-none-eabi-g++.exe", "arm-none-eabi-ld.exe", "bossac.exe",
                         "dfu-util.exe", "espflash.exe", "arduino-fwuploader.exe", "avrdude.exe"})
REFRESH = 4.0  # lasting states are said again this often (the board drops them after 8 s without)
MOODS = {"happy": "h", "amused": "h", "playful": "h", "calm": "h", "excited": "e", "proud": "e", "curious": "c",
         "analysing": "c", "surprised": "w", "confused": "q", "love": "v", "affectionate": "v", "nervous": "f",
         "scared": "f", "worried": "f", "sad": "u", "annoyed": "a", "frustrated": "a", "disagreeing": "a"}
ACTIVITY = {"dizzy": "d", "dance": "e", "celebrate": "e", "lookaround": "c", "edgepeek": "c", "wave": "h",
            "sulk": "a", "sigh": "u"}
TCP_PORT = 8766
HOTSPOT = "192.168.137."  # what Windows' mobile hotspot hands out
REPLY_MOST = 1500  # bytes of one reply sent to the phone
NO_YES = " (I can't take a yes from the desk mascot, so that's a no for now: ask me on the PC or in the phone app.)"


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
    for usb_id in USB_IDS:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Enum\USB\{usb_id}") as k:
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


FAST = (2000000, 1000000, 460800)  # faster cable speeds to try, if the board and its USB chip keep up


class SerialPort:
    """A COM port (115200 baud to start): reads never wait, a write gives up after half a second."""

    def __init__(self, name: str, baud: int = 115200) -> None:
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
            dcb.BaudRate, dcb.ByteSize, dcb.Parity, dcb.StopBits = baud, 8, 0, 0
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

        self.baud = baud

    def set_baud(self, baud: int) -> bool:
        dcb = _DCB()
        dcb.DCBlength = ctypes.sizeof(_DCB)
        if not self.k.GetCommState(self.h, ctypes.byref(dcb)):
            return False
        dcb.BaudRate = baud
        if not self.k.SetCommState(self.h, ctypes.byref(dcb)):
            return False
        self.baud = baud
        return True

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


class TcpPort:
    """The board over Wi-Fi: same lines as the cable."""

    def __init__(self, host: str) -> None:
        self.name = "tcp:" + host
        self.s = socket.create_connection((host, TCP_PORT), timeout=1.0)
        self.s.settimeout(0.5)
        self.heard = time.monotonic()

    def write(self, data: bytes) -> None:
        self.s.sendall(data)

    def read(self) -> bytes:
        if not select.select([self.s], [], [], 0)[0]:
            if time.monotonic() - self.heard > 20:  # it says its fps every 2 s: gone (off Wi-Fi, or restarted)
                raise OSError("the board went quiet")
            return b""
        data = self.s.recv(1024)
        if not data:
            raise OSError("the board closed the connection")
        self.heard = time.monotonic()
        return data

    def close(self) -> None:
        try:
            self.s.close()
        except OSError:
            pass


def wifi_hosts(extra: str = "") -> list[str]:
    """Where a board on Wi-Fi might be: the addresses set by hand, then devices on this PC's mobile hotspot."""
    hosts = [h.strip() for h in extra.split(",") if h.strip()]
    try:
        out = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=3,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        out = ""
    for ip in re.findall(r"^\s*(192\.168\.137\.\d+)\s+\S+\s+dynamic", out, re.M):
        if not ip.endswith((".1", ".255")) and ip not in hosts:
            hosts.append(ip)
    return hosts


def find_all() -> list[str]:
    from . import config

    return find_ports() + ["tcp:" + h for h in wifi_hosts(config.DESK_MASCOT_HOST)]


def open_any(name: str):
    return TcpPort(name[4:]) if name.startswith("tcp:") else SerialPort(name)


def desk_code(path: Path, new: bool = False) -> str:
    """The 6-digit code the phone page must send with a chat; made once, kept in desk_code.txt (new=True: a new one)."""
    try:
        code = "" if new else path.read_text().strip()
        if re.fullmatch(r"\d{6}", code):
            return code
    except OSError:
        pass
    code = f"{secrets.randbelow(1_000_000):06d}"
    path.write_text(code)
    return code


class _Channel:
    """Where ask_remote sends her replies: back to the phone page through the board."""

    def __init__(self, buddy: "DeskBuddy") -> None:
        self.buddy = buddy

    def say(self, text: str) -> None:
        self.buddy._reply(text)

    def confirm(self, question: str) -> bool:
        self.buddy._reply(question + NO_YES)
        return False

    def answer(self, yes: bool) -> None:
        pass


def screen_text(text: str, most: int = 70) -> str:
    """What fits the board's subtitle: plain ASCII, one line, at most `most` characters."""
    t = text.translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"', 0x2013: "-", 0x2014: "-", 0x2026: "..."})
    t = re.sub(r"\s+", " ", re.sub(r"[^\x20-\x7e\s]", "", t)).strip()
    return t if len(t) <= most else t[:most - 3].rstrip() + "..."


# -- the link -----------------------------------------------------------------
class DeskBuddy:
    """Keeps the desk mascot's eyes in step with Juniper. state() gives her astate, activity, emotion and the
    loudness of her voice (0-1 or None); on_event gets the assistant's events. Everything runs on its own thread."""

    def __init__(self, state, open_port=open_any, ports=find_all, is_building=building, clock=time.monotonic,
                 pause=time.sleep, get_assistant=lambda: None, code_file: Path | None = None,
                 on_show_end=lambda show: None, cursor=lambda: None) -> None:
        self.state, self.open_port, self.ports, self.is_building = state, open_port, ports, is_building
        self.clock, self.pause, self.get_assistant = clock, pause, get_assistant
        self.code_file = code_file
        self.outbox: deque[bytes] = deque()  # chat replies, a few lines a pass so the board keeps up
        self.ask_code, self.ask_text, self.asking = "", b"", False
        self.tries, self.locked_until = 0, 0.0
        self.look_x, self.moved_at, self.look_at = None, -1e9, -1e9
        self.show = None  # a video or Juniper's visit on its screens (deskshow.Show)
        self.wanted: list = []  # shows asked for from other threads, started by this one
        self.frame_at: float | None = None  # when the last frame went (None: the board has said it's drawn)
        self.on_show_end = on_show_end
        self.cursor = cursor  # (screen, x, y) of your cursor on the desk display, or None (deskdisplay.py)
        self.cursor_sent = None
        self.walker = None  # Juniper on its screens (deskshow.DeskWalker), drawn by the board
        self.pose_sent, self.placed_sent, self.placed_at = None, [None, None], -1e9
        self.slow: dict[str, set] = {}  # cable speeds a port couldn't do
        self.you_on, self.you_at = False, -1e9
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

    # -- shows on its screens (called from any thread) --
    @property
    def busy(self) -> str:
        """What's on its screens: "video", "tab", "visit" or ""."""
        for show, _ in reversed(self.wanted):
            if show is not None:
                return show.kind
        if self.show is not None:
            return self.show.kind
        return "visit" if self.walker is not None else ""

    @property
    def showing(self) -> str:
        """The video or page on its screens ("video", "tab") or ""."""
        k = self.show.kind if self.show is not None else ""
        for show, _ in self.wanted:
            if show is not None and show.kind != "visit":
                k = show.kind
        return k

    def play(self, show) -> str:
        """Put a show on its screens: "" if it's on, or why not."""
        if not self.linked:
            show.stop()
            return "the desk mascot isn't linked (plug it in, or turn on Wi-Fi in its sketch)"
        if getattr(show, "kind", "") == "visit":
            self.wanted.append((show, "visit"))
            return ""
        self.wanted.append((show, None))
        return ""

    def stop_show(self) -> None:
        self.wanted.append((None, "stop"))

    def leave(self) -> None:
        """Juniper heads back from its screens."""
        self.wanted.append((None, "leave"))

    def end_visit(self) -> None:
        """She's gone from its screens right away (picked up and carried back to the PC screen)."""
        self.wanted.append((None, "gone"))

    @property
    def small(self) -> bool:
        return isinstance(self.port, TcpPort)

    def _shows(self, now: float) -> None:
        while self.wanted:
            show, what = self.wanted.pop(0)
            if what == "leave":
                if self.walker is not None:
                    self.walker.leave()
            elif what == "gone":
                self._end_walk(quiet=True)
            elif what == "stop":
                self._end_show()
            elif what == "visit":
                self._end_walk(quiet=True)
                self.walker, self.pose_sent, self.placed_sent = show, None, [None, None]
                log.info("Desk mascot: Juniper is visiting")
            elif show is not None:
                self._end_show()
                if show.kind == "video" and self.walker is not None:  # a video takes both screens
                    self._end_walk()
                self.show, self.frame_at = show, None
                if hasattr(show, "budget"):
                    show.budget = max(2048, min(16384, getattr(self.port, "baud", 115200) // 60))
                if getattr(show, "start_line", ""):
                    self._send(show.start_line)
                log.info("Desk mascot: showing a %s", show.kind)
        self._walk(now)
        if self.show is None:
            return
        if self.frame_at is not None and now - self.frame_at < 1.5:
            return  # the board is still drawing the last one
        try:
            f = self.show.next_frame(now)
        except Exception:
            log.exception("Desk mascot show failed")
            f = None
        if f is None:
            return self._end_show()
        if f is False:  # nothing new (a page that's sat still)
            return
        head, data = f
        self.port.write(head.encode() + b"\n")
        for i in range(0, len(data), 4096):  # in pieces: each write has its own half-second
            self.port.write(data[i:i + 4096])
        self.frame_at = now

    def _end_show(self, linked: bool = True) -> None:
        show, self.show = self.show, None
        if show is None:
            return
        show.stop()
        if linked and self.port is not None:
            try:
                self._send(getattr(show, "end_line", "Ze"))
            except OSError:
                pass
        try:
            self.on_show_end(show)
        except Exception:
            log.exception("Desk mascot show end")

    # -- Juniper and your cursor, drawn by the board itself --
    def _walk(self, now: float) -> None:
        w = self.walker
        if w is None:
            return
        try:
            alive = w.tick(now)
            if alive:
                key, pal, cells = w.sprite(now)
                if key != self.pose_sent:
                    self.port.write(f"Q{w.cols},{w.rows},{len(pal) + 1}\n".encode()
                                    + b"\x00\x00" + b"".join(c.to_bytes(2, "big") for c in pal) + cells)
                    self.pose_sent = key
                places = w.placements()
                if places != self.placed_sent and now - self.placed_at > 1 / 40:
                    self.placed_at = now
                    for s, (p, was) in enumerate(zip(places, self.placed_sent)):
                        if p != was:
                            self._send(f"O{s},{p[0]},{p[1]},{p[2]},{p[3]}" if p else f"O-{s}")
                    self.placed_sent = places
        except OSError:
            raise
        except Exception:
            log.exception("Desk mascot: Juniper's walk")
            alive = False
        if not alive:
            self._end_walk()

    def _end_walk(self, quiet: bool = False) -> None:
        w, self.walker = self.walker, None
        if w is None:
            return
        if self.port is not None:
            try:
                self._send("O-")
            except OSError:
                pass
        if not quiet:
            try:
                self.on_show_end(w)
            except Exception:
                log.exception("Desk mascot visit end")

    def _send_cursor(self) -> None:
        try:
            c = self.cursor()
        except Exception:
            c = None
        if c != self.cursor_sent:
            self._send(f"H{c[0]},{c[1]},{c[2]}" if c else "H-")
            self.cursor_sent = c

    def _faster(self, port) -> None:
        """Ask the board for a faster cable; it goes back to 115200 by itself if this end doesn't follow."""
        if not hasattr(port, "set_baud"):
            return
        bad = self.slow.setdefault(port.name, set())
        for baud in FAST:
            if baud in bad or self._stop.is_set():
                continue
            try:
                port.write(f"U{baud}\n".encode())
                got = b""
                for _ in range(8):
                    self.pause(0.05)
                    got += port.read()
                    if re.search(rb"(?m)^u\r?$", got):  # its own line: "yes, switching"
                        break
                if not re.search(rb"(?m)^u\r?$", got):
                    log.info("Desk mascot: this sketch doesn't do faster cable speeds")
                    return
                self.pause(0.05)
                if port.set_baud(baud) and self._hello(port, tries=6):
                    log.info("Desk mascot: cable at %d baud", baud)
                    return
            except OSError:
                pass
            bad.add(baud)
            log.info("Desk mascot: %d baud didn't work; trying slower", baud)
            port.set_baud(115200)
            self.pause(3.3)  # it goes back to 115200 three seconds after asking
            if not self._hello(port, tries=8):
                raise OSError("lost the board while trying a faster speed")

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
            busy = self.show is not None or self.walker is not None or self.cursor_sent is not None
            self._stop.wait(0.004 if busy else 0.03 if self.port else 1.0)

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
            for _ in range(min(4, len(self.outbox))):
                self.port.write(self.outbox.popleft() + b"\n")
            self._send_cursor()
            self._shows(now)
        except OSError as exc:
            log.info("Desk mascot link lost (%s)", exc)
            self._let_go()
            self.wait_until = now + 5

    def _find(self, now: float) -> None:
        self.wait_until = now + 10
        names = self.ports()
        said = getattr(self, "said", set())
        self.said = said
        if not names and "none" not in said:
            said.add("none")
            log.info("Desk mascot: no board found yet (plug it in by USB, or see Wi-Fi in the README)")
        for name in names:
            if self.quiet.get(name, 0) > now:
                continue
            try:
                port = self.open_port(name)
            except OSError as exc:
                if name not in said:
                    said.add(name)
                    log.info("Desk mascot: can't open %s yet (%s); close the Serial Monitor if it's open", name, exc)
                continue  # in use (the IDE's Serial Monitor, say): try again later
            if self._hello(port):
                try:
                    self._faster(port)
                except OSError as exc:
                    log.info("Desk mascot: %s", exc)
                    port.close()
                    continue
                self.port, self.held, self.held_at = port, "", -1e9
                self.cursor_sent, self.pose_sent, self.placed_sent = None, None, [None, None]
                self.activity, self.emotion = "idle", "neutral"
                log.info("Desk mascot linked on %s", name)
                while not self.events.empty():  # old news
                    self.events.get_nowait()
                self._send(f"T{int(time.time() + time.localtime().tm_gmtoff)}")  # its clock, in this PC's time
                return
            port.close()
            self.quiet[name] = now + 60  # another sketch on it: leave it alone for a minute
            log.info("%s didn't answer as the desk mascot; leaving it alone for now", name)

    def _hello(self, port, tries: int = 24) -> bool:
        """Ask who it is for up to 6 s (opening the port may restart the board)."""
        got = b""
        for i in range(tries):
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
            line = line.rstrip(b"\r")
            if line in (b"z", b"z!"):  # a frame drawn (or refused)
                self.frame_at = None
            elif line.startswith(b"P"):
                self._phone(line[1:])
            elif m := re.match(rb"fps: ([\d.]+)", line.strip()):
                first = self.fps is None
                self.fps = float(m.group(1))
                now = time.monotonic()
                if first or now - getattr(self, "fps_logged", 0.0) > 20:  # now and then, with where the time goes
                    self.fps_logged = now
                    log.info("Desk mascot draws at %s", line.strip()[5:].decode("latin-1", "replace"))

    # -- the phone page's chat, through the board --
    @property
    def code(self) -> str:
        return desk_code(self._code_path())

    def _code_path(self) -> Path:
        return self.code_file or Path(__file__).resolve().parents[1] / "desk_code.txt"

    def _phone(self, line: bytes) -> None:
        kind, rest = line[:1], line[1:]
        if kind == b"G":  # "show me the code" (G1: the page was reset, make a new one): on the eyes, never in the log
            now = self.clock()
            if rest.strip() == b"1" and now - getattr(self, "new_code_at", -1e9) > 30:
                self.new_code_at = now
                desk_code(self._code_path(), new=True)
                log.info("Desk mascot: the phone page was reset, made a new chat code")
            self._send("Jk" + self.code)
            log.info("Desk mascot: showing the chat code on its eyes")
        elif kind == b"A":
            self.ask_code, self.ask_text = rest.decode("ascii", "replace").strip(), b""
        elif kind == b"B":
            self.ask_text = (self.ask_text + rest)[:4000]
        elif kind == b"E":
            self._ask(self.ask_text.replace(b"\x1e", b"\n").decode("utf-8", "replace").strip())

    def _ask(self, text: str) -> None:
        now = self.clock()
        if now < self.locked_until:
            return self._queue(b"R!locked")
        if not secrets.compare_digest(self.ask_code.encode(), self.code.encode()):
            self.tries += 1
            if self.tries >= 5:
                self.tries, self.locked_until = 0, now + 600
                log.warning("Desk mascot: five wrong chat codes, chat locked for ten minutes")
            return self._queue(b"R!code")
        self.tries = 0
        a = self.get_assistant()
        if a is None:
            return self._queue(b"R!wait")
        if self.asking:
            return self._queue(b"R!busy")
        if not text:
            return self._queue(b"R2")
        self.asking = True

        def run() -> None:
            try:
                a.ask_remote(text, _Channel(self))
            except Exception as exc:
                log.exception("Desk mascot chat failed")
                self._reply(f"Something broke: {exc}")
            finally:
                self.asking = False
                self._queue(b"R2")

        threading.Thread(target=run, name="desk-mascot-chat", daemon=True).start()

    def _reply(self, text: str) -> None:
        """One message of hers: to the phone in pieces (R0, R+..., R1), and as a subtitle on the eyes."""
        if not text:
            return
        data = text.replace("\r", "").replace("\n", "\x1e").encode("utf-8")
        if len(data) > REPLY_MOST:
            data = data[:REPLY_MOST - 3].decode("utf-8", "ignore").encode("utf-8") + "\u2026".encode("utf-8")
        lines = [b"R0", *(b"R+" + data[i:i + 18] for i in range(0, len(data), 18)), b"R1"]
        if t := screen_text(text):
            lines = [b"X", *(b"W" + t[i:i + 19].encode() for i in range(0, len(t), 19)), b"Y"] + lines
        self._queue(*lines)

    def _queue(self, *lines: bytes) -> None:
        self.outbox.extend(lines)  # deque appends are thread-safe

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
        x = s.get("x")  # where she is on the screen, 0 to 1: the eyes follow her while she moves
        if x is not None:
            if self.look_x is None or abs(x - self.look_x) > 0.03:
                self.look_x, self.moved_at = x, now
            if now - self.moved_at < 1.5 and now - self.look_at > 0.3:
                self._send(f"L{max(-10, min(10, round((x - 0.5) * 20)))},0")
                self.look_at = now
        you = s.get("you")  # how loud you are while you're talking to her (None: you aren't)
        if you is not None and now - self.you_at > 0.15:
            self._send(f"V{max(1, min(9, round(you * 9)))}")
            self.you_on, self.you_at = True, now
        elif you is None and self.you_on:
            self._send("V0")
            self.you_on = False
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
        self._end_show(linked=False)
        self._end_walk()
        port, self.port = self.port, None
        if port is None:
            return
        if goodbye:
            try:
                port.write(b"J0\n")
            except OSError:
                pass
        port.close()
