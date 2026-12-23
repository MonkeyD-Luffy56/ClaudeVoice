"""Runs Python code the companion wrote, shut off from the rest of the PC.

The program runs in a Windows AppContainer, the isolation Store apps use, without any capabilities: no network, and no
access to your files, the app or its memory. It gets a copy of the project in a folder of its own, a copy of the Python
runtime (with numpy, Pillow and the Office file libraries) to read, and limits on time, memory, processes and disk. Afterwards only results of
harmless kinds (pictures, text, data, sound, Office files) are copied back, and never over a file of yours.

If Windows can't set this up, nothing is run: there's no fallback to running it without isolation.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from . import config

log = logging.getLogger(__name__)
PROFILE = "ClaudeVoice.Sandbox"
SECONDS, MEMORY, PROCESSES, DISK, OUTPUT = 60, 768 << 20, 8, 200 << 20, 2 << 20
BRING_BACK = {".png", ".jpg", ".gif", ".bmp", ".txt", ".md", ".csv", ".json", ".svg", ".wav", ".pptx", ".docx", ".xlsx"}
_PACKAGES = ("numpy", "numpy.libs", "PIL", "pillow.libs", "pptx", "docx", "openpyxl", "et_xmlfile", "lxml", "xlsxwriter",
             "typing_extensions.py", "cv2")
_LEAVE = shutil.ignore_patterns("site-packages", "test", "tests", "idlelib", "ensurepip", "turtledemo", "lib2to3", "__pycache__",
                                "*.pyc")
_NO_WINDOW = 0x08000000
_lock = threading.Lock()  # one program at a time


class SandboxError(RuntimeError):
    pass


class _Caps(ctypes.Structure):
    _fields_ = [("sid", ctypes.c_void_p), ("caps", ctypes.c_void_p), ("count", wt.DWORD), ("reserved", wt.DWORD)]


class _Startup(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("r1", wt.LPWSTR), ("desktop", wt.LPWSTR), ("title", wt.LPWSTR), ("x", wt.DWORD),
                ("y", wt.DWORD), ("w", wt.DWORD), ("h", wt.DWORD), ("cw", wt.DWORD), ("ch", wt.DWORD),
                ("fill", wt.DWORD), ("flags", wt.DWORD), ("show", wt.WORD), ("cb2", wt.WORD), ("r2", ctypes.c_void_p),
                ("stdin", wt.HANDLE), ("stdout", wt.HANDLE), ("stderr", wt.HANDLE), ("attributes", ctypes.c_void_p)]


class _Process(ctypes.Structure):
    _fields_ = [("process", wt.HANDLE), ("thread", wt.HANDLE), ("pid", wt.DWORD), ("tid", wt.DWORD)]


class _Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [("t1", ctypes.c_int64), ("t2", ctypes.c_int64), ("flags", wt.DWORD), ("ws1", ctypes.c_size_t),
                ("ws2", ctypes.c_size_t), ("processes", wt.DWORD), ("affinity", ctypes.c_size_t), ("priority", wt.DWORD),
                ("scheduling", wt.DWORD), ("io", ctypes.c_uint64 * 6), ("process_memory", ctypes.c_size_t),
                ("job_memory", ctypes.c_size_t), ("peak1", ctypes.c_size_t), ("peak2", ctypes.c_size_t)]


class _Security(ctypes.Structure):
    _fields_ = [("length", wt.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", wt.BOOL)]


_k = ctypes.WinDLL("kernel32", use_last_error=True)
_k.CreateFileW.restype = _k.CreateJobObjectW.restype = wt.HANDLE
_k.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
_k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
_k.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
_k.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
_k.TerminateJobObject.argtypes = _k.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
_k.ResumeThread.argtypes = _k.CloseHandle.argtypes = [wt.HANDLE]
_k.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
_k.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
_k.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.c_size_t)]
_k.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
                                         ctypes.c_void_p, ctypes.c_void_p]
_k.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
_k.DeleteProcThreadAttributeList.restype = None
_k.CreateProcessW.argtypes = [wt.LPCWSTR, wt.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wt.BOOL, wt.DWORD,
                              ctypes.c_void_p, wt.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p]


def _check(ok, what: str) -> None:
    if not ok:
        raise SandboxError(f"{what} ({ctypes.WinError(ctypes.get_last_error())})")


def _sid() -> tuple[ctypes.c_void_p, str]:
    """The container's identity, as a pointer and as text for icacls."""
    env, sid = ctypes.WinDLL("userenv"), ctypes.c_void_p()
    got = env.CreateAppContainerProfile(PROFILE, PROFILE, "Runs code Claude Voice wrote", None, 0, ctypes.byref(sid))
    if got & 0xFFFFFFFF == 0x800700B7:  # it exists already
        got = env.DeriveAppContainerSidFromAppContainerName(PROFILE, ctypes.byref(sid))
    if got or not sid:
        raise SandboxError(f"Windows can't make the container (0x{got & 0xFFFFFFFF:08X})")
    text, adv = wt.LPWSTR(), ctypes.WinDLL("advapi32", use_last_error=True)
    _check(adv.ConvertSidToStringSidW(sid, ctypes.byref(text)), "the container has no identity")
    return sid, text.value


def _grant(folder: Path, sid: str, rights: str) -> None:
    done = subprocess.run(["icacls", str(folder), "/grant", f"*{sid}:(OI)(CI){rights}", "/Q"], capture_output=True,
                          creationflags=_NO_WINDOW, timeout=120)
    if done.returncode:
        raise SandboxError("access for the container couldn't be set")


def _home() -> Path:
    return config.WORKSHOP / ".sandbox"


def _runtime(sid: str) -> Path:
    """A copy of Python the container may read, made the first time."""
    ready = _home() / f"python-{sys.version_info[0]}.{sys.version_info[1]}.{sys.version_info[2]}-5"
    if ready.exists():
        return ready
    for old in _home().glob("python-*"):
        shutil.rmtree(old, ignore_errors=True)
    base, part = Path(sys.base_prefix), ready.with_name("python-part")
    part.mkdir(parents=True)
    _grant(part, sid, "RX")  # before the copy, so every file inherits it
    for f in base.glob("*"):
        if f.suffix.lower() in (".exe", ".dll") and f.stem.lower().startswith(("python", "vcruntime")) and f.stem.lower() != "pythonw":
            shutil.copy(f, part / f.name)
    shutil.copytree(base / "Lib", part / "Lib", ignore=_LEAVE, copy_function=shutil.copy)
    shutil.copytree(base / "DLLs", part / "DLLs", ignore=_LEAVE, copy_function=shutil.copy)
    site = Path(sys.prefix) / "Lib" / "site-packages"
    for name in _PACKAGES:
        if (site / name).is_dir():
            shutil.copytree(site / name, part / "Lib" / "site-packages" / name, copy_function=shutil.copy,
                            ignore=shutil.ignore_patterns("tests", "__pycache__", "*.pyi", "*.lib"))
        elif (site / name).is_file():
            shutil.copy(site / name, part / "Lib" / "site-packages" / name)
    # Python makes temporary folders private to their owner, which shuts out the container that made them
    (part / "Lib" / "site-packages" / "sitecustomize.py").write_text(
        "import os\n_mkdir = os.mkdir\nos.mkdir = lambda path, mode=0o777, **more: _mkdir(path, 0o777, **more)\n", encoding="utf-8")
    part.replace(ready)
    log.info("Sandbox: Python copied to %s", ready)
    return ready


def _size(folder: Path) -> int:
    total = 0
    for base, _, names in os.walk(folder):
        for n in names:
            try:
                total += os.lstat(os.path.join(base, n)).st_size
            except OSError:
                pass
    return total


def _copy(src: Path, dst: Path) -> None:
    """The project without links (which could lead out of it), hidden and key files."""
    from .worker import _HIDDEN, _SKIP

    total = 0
    for base, dirs, names in os.walk(src):
        here = Path(base)
        dirs[:] = [d for d in dirs if d.lower() not in _SKIP and not d.startswith(".")
                   and not (here / d).is_symlink() and not (here / d).is_junction()]
        for n in names:
            p = here / n
            if p.is_symlink() or _HIDDEN.search(str(p)):
                continue
            total += p.stat().st_size
            if total > DISK // 2:
                raise SandboxError("the project is too big to test in the sandbox")
            to = dst / p.relative_to(src)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(p, to)


def _prints(folder: Path) -> dict[Path, tuple[int, int]]:
    return {p.relative_to(folder): (p.stat().st_mtime_ns, p.stat().st_size) for p in folder.rglob("*")
            if p.is_file() and not p.is_symlink()}


def run(folder: Path, script: str, args: list[str] = (), seconds: float = SECONDS, bring_back: str = "") -> dict:
    """Run folder/script in the container. Returns {"code", "output", "seconds", "stopped", "files"}; "stopped" says why
    it was ended early. bring_back: "" for nothing, "new" for new files only, "all" for changed ones too. Raises SandboxError if it couldn't be run in isolation."""
    folder = folder.resolve()
    target = (folder / script).resolve()
    if folder not in target.parents or target.suffix.lower() != ".py" or not target.is_file():
        raise SandboxError(f"there's no Python file called {script} in the project")
    with _lock:
        sid, text = _sid()
        runtime = _runtime(text)
        box = _home() / f"run-{uuid.uuid4().hex[:8]}"
        work = box / "project"
        try:
            work.mkdir(parents=True)
            _grant(work, text, "M")
            _copy(folder, work)
            (work / ".tmp").mkdir()
            before = _prints(work)
            result = _start(runtime, work, target.relative_to(folder), list(args)[:20], box / "output.txt", sid, seconds)
            result["files"] = []
            if bring_back:
                after = _prints(work)
                for rel, p in sorted(after.items()):
                    if before.get(rel) != p and rel.suffix.lower() in BRING_BACK and not rel.parts[0].startswith(".") \
                            and len(result["files"]) < 50:
                        to = (folder / rel)
                        if folder not in to.resolve().parents or to.exists() and bring_back != "all":
                            continue
                        to.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(work / rel, to)
                        result["files"].append(rel.as_posix())
            return result
        except OSError as exc:
            raise SandboxError(str(exc)) from exc
        finally:
            ctypes.WinDLL("advapi32").FreeSid(sid)
            shutil.rmtree(box, ignore_errors=True)


def _start(runtime: Path, work: Path, script: Path, args: list[str], out: Path, sid, seconds: float) -> dict:
    windows = os.environ.get("SystemRoot", r"C:\Windows")
    env = {"SystemRoot": windows, "PATH": f"{runtime};{windows}\\System32", "TEMP": str(work / ".tmp"), "TMP": str(work / ".tmp"),
           "PYTHONPATH": str(work), "PYTHONHOME": str(runtime), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8",
           "USERPROFILE": str(work), "LOCALAPPDATA": str(work / ".tmp"), "APPDATA": str(work / ".tmp"),
           "OPENBLAS_NUM_THREADS": "2"}  # nothing from the app's own environment
    block = ctypes.create_unicode_buffer("\0".join(f"{a}={b}" for a, b in sorted(env.items())) + "\0\0")
    line = ctypes.create_unicode_buffer(subprocess.list2cmdline([str(runtime / "python.exe"), "-s", "-B", "-u", str(work / script), *args]))
    handles: list = []
    attributes = None
    try:
        share = _Security(ctypes.sizeof(_Security), None, True)
        files = []
        for name, access, how in ((str(out), 0x40000000, 2), ("NUL", 0x80000000, 3)):
            h = _k.CreateFileW(name, access, 3, ctypes.byref(share), how, 0, None)
            _check(h not in (None, wt.HANDLE(-1).value), "no output file")
            handles.append(h)
            files.append(h)
        job = _k.CreateJobObjectW(None, None)
        _check(job, "no job")
        handles.append(job)
        # active processes, below-normal priority, memory, die on crash, end everything when this handle closes
        limits = _Limits(flags=0x8 | 0x20 | 0x200 | 0x400 | 0x2000, processes=PROCESSES, priority=0x4000, job_memory=MEMORY)
        _check(_k.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)), "no limits")
        ui = wt.DWORD(0xFF)  # no clipboard, other windows, desktops or shutdown
        _check(_k.SetInformationJobObject(job, 4, ctypes.byref(ui), 4), "no limits")

        size = ctypes.c_size_t()
        _k.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
        attributes = ctypes.create_string_buffer(size.value)
        _check(_k.InitializeProcThreadAttributeList(attributes, 2, 0, ctypes.byref(size)), "no attributes")
        caps = _Caps(sid, None, 0, 0)
        _check(_k.UpdateProcThreadAttribute(attributes, 0, 0x20009, ctypes.byref(caps), ctypes.sizeof(caps), None, None),
               "no container")
        shared = (wt.HANDLE * 2)(*files)
        _check(_k.UpdateProcThreadAttribute(attributes, 0, 0x20002, shared, ctypes.sizeof(shared), None, None), "no output")
        start, proc = _Startup(), _Process()
        start.cb, start.flags = ctypes.sizeof(start), 0x100
        start.stdin, start.stdout, start.stderr = files[1], files[0], files[0]
        start.attributes = ctypes.cast(attributes, ctypes.c_void_p)
        # suspended, so the limits are on before its first instruction
        _check(_k.CreateProcessW(str(runtime / "python.exe"), line, None, None, True, 0x4 | 0x400 | 0x80000 | _NO_WINDOW, block,
                                 str(work), ctypes.byref(start), ctypes.byref(proc)), "it couldn't be started")
        handles += [proc.process, proc.thread]
        if not _k.AssignProcessToJobObject(job, proc.process):
            _k.TerminateProcess(proc.process, 1)
            raise SandboxError("it couldn't be limited")
        began = time.monotonic()
        _k.ResumeThread(proc.thread)
        stopped, looked = "", began
        while _k.WaitForSingleObject(proc.process, 200):
            now = time.monotonic()
            if now - began > seconds:
                stopped = f"it was still running after {seconds:.0f} seconds"
            elif out.stat().st_size > OUTPUT:
                stopped = "it printed too much"
            elif now - looked > 1:
                looked = now
                if _size(work) > DISK:
                    stopped = "it wrote too much to disk"
            if stopped:
                break
        _k.TerminateJobObject(job, 1)  # and anything it left running
        _k.WaitForSingleObject(proc.process, 5000)
        code = wt.DWORD()
        _k.GetExitCodeProcess(proc.process, ctypes.byref(code))
        took = time.monotonic() - began
    finally:
        if attributes is not None:
            _k.DeleteProcThreadAttributeList(attributes)
        for h in reversed(handles):
            _k.CloseHandle(h)
    with out.open("rb") as f:
        f.seek(max(0, out.stat().st_size - 6000))
        said = f.read().decode("utf-8", "replace").replace(str(work), "<project>").replace("\r\n", "\n")
    return {"code": -1 if stopped else ctypes.c_int32(code.value).value, "output": said.strip(), "seconds": round(took, 1),
            "stopped": stopped}


def describe(script: str, r: dict) -> str:
    """A result as text, for Claude."""
    how = f"stopped: {r['stopped']}" if r["stopped"] else "finished normally" if r["code"] == 0 else f"ended with an error (code {r['code']})"
    return f"{script}: {how}, {r['seconds']} s" + (f"; made {', '.join(r['files'])}" if r.get("files") else "") \
        + f"\n{re.sub(chr(0), '', r['output']) or '(no output)'}"


def works() -> str:
    """"" if code can be run safely here, otherwise the reason it can't."""
    try:
        sid, _ = _sid()
        ctypes.WinDLL("advapi32").FreeSid(sid)
        return ""
    except (SandboxError, OSError) as exc:
        return str(exc)


def clean() -> None:
    """Folders left over from a run that was cut off."""
    for old in _home().glob("run-*"):
        shutil.rmtree(old, ignore_errors=True)
