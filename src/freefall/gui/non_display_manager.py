"""Headless Non-Display Background Manager for SkyBlitz.

Allows SkyBlitz to manage applications and tasks strictly in the background
without using the visible display, screen capture, or physical mouse cursor:
- Accurate Win32 process & window enumeration (`CreateToolhelp32Snapshot` +
  `EnumWindows` + memory counters) with exact per-app instance counts.
- Background app launching (`SW_SHOWMINNOACTIVE` / `SW_HIDE`, no focus steal).
- Accurate app stopping (`WM_CLOSE` via `PostMessageW`, optional process
  termination) reporting exact found / stopped / remaining counts.
- Strict self-protection & critical OS protection: SkyBlitz itself, its own
  GUI/brain PIDs, and core Windows processes can NEVER be stopped or turned off.
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .process_reaper import reap_target_processes

# Win32 constants
TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010
PROCESS_TERMINATE = 0x0001
WM_CLOSE = 0x0010
SW_HIDE = 0
SW_MAXIMIZE = 3
SW_MINIMIZE = 6
SW_SHOWMINNOACTIVE = 7
SW_RESTORE = 9
STARTF_USESHOWWINDOW = 0x00000001
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)

PROTECTED_EXES: frozenset[str] = frozenset(
    {
        "skyblitz.exe",
        "freefall.exe",
        "python.exe",
        "pythonw.exe",
        "py.exe",
        "system",
        "system idle process",
        "registry",
        "memory compression",
        "smss.exe",
        "csrss.exe",
        "wininit.exe",
        "services.exe",
        "lsass.exe",
        "winlogon.exe",
        "dwm.exe",
        "svchost.exe",
        "explorer.exe",
        "sihost.exe",
        "fontdrvhost.exe",
    }
)

PROTECTED_ALIASES: frozenset[str] = frozenset(
    {
        "skyblitz",
        "freefall",
        "self",
        "myself",
        "this app",
        "skyblitz app",
        "skyblitz gui",
        "skyblitz brain",
        "brain",
        "python",
        "pythonw",
        "explorer",
        "windows",
        "system",
        "dwm",
        "csrss",
        "lsass",
        "winlogon",
        "services",
    }
)

# Allowlisted background launch targets (no arbitrary raw shell execution).
BG_APP_CATALOG: dict[str, dict[str, Any]] = {
    "task manager": {"label": "Task Manager", "exe": "taskmgr.exe", "candidates": (r"%SystemRoot%\System32\taskmgr.exe",)},
    "taskmgr": {"label": "Task Manager", "exe": "taskmgr.exe", "candidates": (r"%SystemRoot%\System32\taskmgr.exe",)},
    "notepad": {"label": "Notepad", "exe": "notepad.exe", "candidates": (r"%SystemRoot%\System32\notepad.exe",)},
    "calculator": {"label": "Calculator", "exe": "calc.exe", "candidates": (r"%SystemRoot%\System32\calc.exe",)},
    "calc": {"label": "Calculator", "exe": "calc.exe", "candidates": (r"%SystemRoot%\System32\calc.exe",)},
    "paint": {"label": "Paint", "exe": "mspaint.exe", "candidates": (r"%SystemRoot%\System32\mspaint.exe",)},
    "mspaint": {"label": "Paint", "exe": "mspaint.exe", "candidates": (r"%SystemRoot%\System32\mspaint.exe",)},
    "cmd": {"label": "Command Prompt", "exe": "cmd.exe", "candidates": (r"%SystemRoot%\System32\cmd.exe",), "console": True},
    "command prompt": {"label": "Command Prompt", "exe": "cmd.exe", "candidates": (r"%SystemRoot%\System32\cmd.exe",), "console": True},
    "powershell": {"label": "PowerShell", "exe": "powershell.exe", "candidates": (r"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe",), "console": True},
    "chrome": {
        "label": "Google Chrome",
        "exe": "chrome.exe",
        "candidates": (
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
        ),
    },
    "google chrome": {
        "label": "Google Chrome",
        "exe": "chrome.exe",
        "candidates": (
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
        ),
    },
    "edge": {
        "label": "Microsoft Edge",
        "exe": "msedge.exe",
        "candidates": (
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        ),
    },
    "msedge": {
        "label": "Microsoft Edge",
        "exe": "msedge.exe",
        "candidates": (
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        ),
    },
    "firefox": {
        "label": "Firefox",
        "exe": "firefox.exe",
        "candidates": (
            r"%ProgramFiles%\Mozilla Firefox\firefox.exe",
            r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe",
        ),
    },
    "brave": {
        "label": "Brave Browser",
        "exe": "brave.exe",
        "candidates": (
            r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe",
        ),
    },
    "vscode": {
        "label": "VS Code",
        "exe": "Code.exe",
        "candidates": (
            r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe",
            r"%ProgramFiles%\Microsoft VS Code\Code.exe",
        ),
    },
    "code": {
        "label": "VS Code",
        "exe": "Code.exe",
        "candidates": (
            r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe",
            r"%ProgramFiles%\Microsoft VS Code\Code.exe",
        ),
    },
    "utorrent": {
        "label": "uTorrent",
        "exe": "uTorrent.exe",
        "candidates": (
            r"%APPDATA%\uTorrent\uTorrent.exe",
            r"%ProgramFiles%\uTorrent\uTorrent.exe",
            r"%ProgramFiles(x86)%\uTorrent\uTorrent.exe",
        ),
    },
    "spotify": {
        "label": "Spotify",
        "exe": "Spotify.exe",
        "candidates": (r"%AppData%\Spotify\Spotify.exe",),
    },
    "brave browser": {
        "label": "Brave Browser",
        "exe": "brave.exe",
        "candidates": (
            r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe",
        ),
    },
    "terminal": {
        "label": "Windows Terminal",
        "exe": "wt.exe",
        "candidates": (r"%LocalAppData%\Microsoft\WindowsApps\wt.exe",),
    },
    "windows terminal": {
        "label": "Windows Terminal",
        "exe": "wt.exe",
        "candidates": (r"%LocalAppData%\Microsoft\WindowsApps\wt.exe",),
    },
}

_APP_NAME_TO_EXE: dict[str, str] = {
    "notepad": "notepad.exe",
    "calc": "calc.exe",
    "calculator": "calculatorapp.exe",
    "paint": "mspaint.exe",
    "mspaint": "mspaint.exe",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "msedge": "msedge.exe",
    "firefox": "firefox.exe",
    "brave": "brave.exe",
    "brave browser": "brave.exe",
    "vscode": "code.exe",
    "vs code": "code.exe",
    "code": "code.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "powershell": "powershell.exe",
    "pwsh": "pwsh.exe",
    "terminal": "windowsterminal.exe",
    "windows terminal": "windowsterminal.exe",
    "wt": "wt.exe",
    "utorrent": "utorrent.exe",
    "spotify": "spotify.exe",
    "task manager": "taskmgr.exe",
    "taskmgr": "taskmgr.exe",
}

_STOP_ALIASES: dict[str, tuple[str, ...]] = {
    "calculator": ("calc.exe", "calculatorapp.exe", "win32calc.exe"),
    "calc": ("calc.exe", "calculatorapp.exe", "win32calc.exe"),
    "chrome": ("chrome.exe",),
    "google chrome": ("chrome.exe",),
    "edge": ("msedge.exe",),
    "microsoft edge": ("msedge.exe",),
    "msedge": ("msedge.exe",),
    "firefox": ("firefox.exe",),
    "brave": ("brave.exe",),
    "brave browser": ("brave.exe",),
    "notepad": ("notepad.exe",),
    "paint": ("mspaint.exe",),
    "mspaint": ("mspaint.exe",),
    "cmd": ("cmd.exe",),
    "command prompt": ("cmd.exe",),
    "powershell": ("powershell.exe", "pwsh.exe"),
    "pwsh": ("pwsh.exe", "powershell.exe"),
    "terminal": ("windowsterminal.exe", "wt.exe", "powershell.exe", "pwsh.exe", "cmd.exe"),
    "windows terminal": ("windowsterminal.exe", "wt.exe"),
    "vscode": ("code.exe",),
    "vs code": ("code.exe",),
    "code": ("code.exe",),
    "spotify": ("spotify.exe",),
    "utorrent": ("utorrent.exe",),
    "task manager": ("taskmgr.exe",),
    "taskmgr": ("taskmgr.exe",),
}


@dataclass(frozen=True)
class WindowEntry:
    hwnd: int
    pid: int
    title: str
    visible: bool


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    parent_pid: int
    exe: str
    window_count: int = 0
    visible_windows: int = 0
    titles: tuple[str, ...] = ()
    memory_mb: float = 0.0
    protected: bool = False
    is_self: bool = False


@dataclass(frozen=True)
class AppGroup:
    exe: str
    display_name: str
    count: int
    pids: tuple[int, ...]
    window_count: int
    visible_windows: int
    memory_mb: float
    protected: bool
    is_self: bool
    titles: tuple[str, ...] = ()


@dataclass(frozen=True)
class BackgroundSnapshot:
    total_processes: int
    total_apps: int
    total_windows: int
    protected_count: int
    apps: tuple[AppGroup, ...]
    processes: tuple[ProcessInfo, ...]
    captured_at: float


@dataclass(frozen=True)
class NonDisplayResult:
    matched: bool
    ok: bool
    action: str
    summary: str
    detail: str = ""
    found_count: int = 0
    stopped_count: int = 0
    remaining_count: int = 0
    protected: bool = False
    pids: tuple[int, ...] = ()
    elapsed_ms: float = 0.0


# ---------------------------------------------------- Self & System Protection

_PROT_LOCK = threading.Lock()
_EXTRA_PROTECTED_PIDS: set[int] = set()


def register_protected_pid(pid: int | None) -> None:
    """Register a PID (such as the SkyBlitz brain subprocess) as unkillable."""
    if pid is None or int(pid) <= 0:
        return
    with _PROT_LOCK:
        _EXTRA_PROTECTED_PIDS.add(int(pid))


def unregister_protected_pid(pid: int | None) -> None:
    if pid is None:
        return
    with _PROT_LOCK:
        _EXTRA_PROTECTED_PIDS.discard(int(pid))


def protected_pids() -> set[int]:
    """Return all PIDs that SkyBlitz refuses to stop or modify."""
    with _PROT_LOCK:
        extra = set(_EXTRA_PROTECTED_PIDS)
    own = os.getpid()
    pids = {0, 4, own, *extra}
    return pids


def is_protected_name(name: str) -> bool:
    low = " ".join((name or "").strip().lower().split())
    if not low:
        return True
    base = low[:-4] if low.endswith(".exe") else low
    return (
        low in PROTECTED_EXES
        or f"{base}.exe" in PROTECTED_EXES
        or low in PROTECTED_ALIASES
        or base in PROTECTED_ALIASES
        or "skyblitz" in low
        or "freefall" in low
    )


def is_protected_process(pid: int, exe: str = "") -> bool:
    if int(pid) in protected_pids():
        return True
    if exe and is_protected_name(exe):
        return True
    return False


# ---------------------------------------------------- Native Win32 Enumeration

class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def _win32_raw_processes() -> list[tuple[int, int, str, float]]:
    """Return ``[(pid, parent_pid, exe_name, memory_mb)]`` via Win32 Toolhelp."""
    if sys.platform != "win32":
        return []
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE

    mem_fn = getattr(kernel32, "K32GetProcessMemoryInfo", None)
    if mem_fn is not None:
        mem_fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
        mem_fn.restype = wintypes.BOOL

    INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return []

    rows: list[tuple[int, int, str, float]] = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = bool(kernel32.Process32FirstW(snap, ctypes.byref(entry)))
        while ok:
            pid = int(entry.th32ProcessID)
            ppid = int(entry.th32ParentProcessID)
            exe = str(entry.szExeFile or "")
            mem_mb = 0.0
            if mem_fn is not None and pid > 4:
                hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid)
                if hproc:
                    try:
                        pmc = _PROCESS_MEMORY_COUNTERS()
                        pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
                        if mem_fn(hproc, ctypes.byref(pmc), pmc.cb):
                            mem_mb = round(pmc.WorkingSetSize / (1024.0 * 1024.0), 1)
                    finally:
                        kernel32.CloseHandle(hproc)
            rows.append((pid, ppid, exe, mem_mb))
            ok = bool(kernel32.Process32NextW(snap, ctypes.byref(entry)))
    finally:
        kernel32.CloseHandle(snap)
    return rows


def _win32_windows() -> list[WindowEntry]:
    """Enumerate top-level windows without activating or touching focus."""
    if sys.platform != "win32":
        return []
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int

    out: list[WindowEntry] = []

    def _cb(hwnd: int, _lp: int) -> bool:
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        vis = bool(user32.IsWindowVisible(hwnd))
        length = int(user32.GetWindowTextLengthW(hwnd))
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(min(256, length + 1))
            user32.GetWindowTextW(hwnd, buf, len(buf))
            title = buf.value.strip()
        out.append(WindowEntry(hwnd=int(hwnd), pid=int(pid.value), title=title, visible=vis))
        return True

    cb = WNDENUMPROC(_cb)
    user32.EnumWindows(cb, 0)
    return out


def _resolve_target_exes(target: str) -> tuple[str, ...]:
    raw = " ".join((target or "").strip().lower().split())
    if not raw:
        return ()
    if raw in _STOP_ALIASES:
        return _STOP_ALIASES[raw]
    if raw.endswith(".exe"):
        return (raw,)
    mapped = _APP_NAME_TO_EXE.get(raw)
    if mapped:
        return (mapped,)
    return (f"{raw}.exe", raw)


def _display_name_for_exe(exe: str) -> str:
    low = exe.lower()
    if low == "code.exe":
        return "VS Code"
    if low == "msedge.exe":
        return "Microsoft Edge"
    if low == "taskmgr.exe":
        return "Task Manager"
    if low == "explorer.exe":
        return "Windows Explorer"
    base = exe[:-4] if low.endswith(".exe") else exe
    return base[:1].upper() + base[1:] if base else exe


# --------------------------------------------------------- Non-Display Manager

class NonDisplayManager:
    """Headless background app & process controller for SkyBlitz."""

    def __init__(
        self,
        *,
        process_provider: Callable[[], list[tuple[int, int, str, float]]] | None = None,
        window_provider: Callable[[], list[WindowEntry]] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._enabled: bool = False
        self._process_provider = process_provider or _win32_raw_processes
        self._window_provider = window_provider or _win32_windows
        self._subscribers: list[Callable[[str, dict[str, Any]], None]] = []

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    def set_enabled(self, enabled: bool) -> bool:
        with self._lock:
            self._enabled = bool(enabled)
            state = self._enabled
        self._emit("toggle", {"enabled": state})
        return state

    def subscribe(self, cb: Callable[[str, dict[str, Any]], None]) -> Callable[[], None]:
        with self._lock:
            if cb not in self._subscribers:
                self._subscribers.append(cb)

        def _unsub() -> None:
            with self._lock:
                if cb in self._subscribers:
                    self._subscribers.remove(cb)

        return _unsub

    def _emit(self, kind: str, payload: dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subscribers)
        for cb in subs:
            try:
                cb(kind, payload)
            except Exception:
                pass

    def snapshot(self) -> BackgroundSnapshot:
        """Collect an exact headless snapshot of running apps and windows."""
        raw_procs = self._process_provider()
        raw_wins = self._window_provider()

        wins_by_pid: dict[int, list[WindowEntry]] = {}
        for w in raw_wins:
            wins_by_pid.setdefault(int(w.pid), []).append(w)

        prot_pids = protected_pids()
        procs: list[ProcessInfo] = []
        grouped: dict[str, list[ProcessInfo]] = {}

        for pid, ppid, exe, mem_mb in raw_procs:
            wlist = wins_by_pid.get(pid, [])
            vis_count = sum(1 for w in wlist if w.visible)
            titles = tuple(dict.fromkeys(w.title for w in wlist if w.title and w.visible))[:4]
            is_self = pid in prot_pids
            prot = is_self or is_protected_process(pid, exe)
            info = ProcessInfo(
                pid=pid,
                parent_pid=ppid,
                exe=exe or f"pid-{pid}",
                window_count=len(wlist),
                visible_windows=vis_count,
                titles=titles,
                memory_mb=mem_mb,
                protected=prot,
                is_self=is_self,
            )
            procs.append(info)
            key = (exe or f"pid-{pid}").lower()
            grouped.setdefault(key, []).append(info)

        apps: list[AppGroup] = []
        for _key, items in grouped.items():
            exe = items[0].exe
            pids = tuple(i.pid for i in items)
            w_total = sum(i.window_count for i in items)
            v_total = sum(i.visible_windows for i in items)
            mem_total = round(sum(i.memory_mb for i in items), 1)
            prot = any(i.protected for i in items)
            self_flag = any(i.is_self for i in items)
            titles = tuple(dict.fromkeys(t for i in items for t in i.titles))[:4]
            apps.append(
                AppGroup(
                    exe=exe,
                    display_name=_display_name_for_exe(exe),
                    count=len(items),
                    pids=pids,
                    window_count=w_total,
                    visible_windows=v_total,
                    memory_mb=mem_total,
                    protected=prot,
                    is_self=self_flag,
                    titles=titles,
                )
            )

        # Put SkyBlitz/protected & windowed user apps clearly sortable (windowed user apps + highest count/RAM first)
        apps.sort(key=lambda a: (-int(a.visible_windows > 0), -a.count, -a.memory_mb, a.exe.lower()))
        return BackgroundSnapshot(
            total_processes=len(procs),
            total_apps=len(apps),
            total_windows=sum(1 for w in raw_wins if w.visible and w.title),
            protected_count=sum(1 for p in procs if p.protected),
            apps=tuple(apps),
            processes=tuple(procs),
            captured_at=time.time(),
        )

    def count_app(self, target: str) -> NonDisplayResult:
        t0 = time.perf_counter()
        snap = self.snapshot()
        exes = set(_resolve_target_exes(target))
        matches = [p for p in snap.processes if p.exe.lower() in exes]
        pids = tuple(p.pid for p in matches)
        prot = is_protected_name(target) or any(p.protected for p in matches)
        win_count = sum(p.visible_windows for p in matches)
        elapsed = (time.perf_counter() - t0) * 1000.0
        return NonDisplayResult(
            matched=True,
            ok=True,
            action="count",
            summary=f"{target}: {len(matches)} background process(es), {win_count} visible window(s)",
            detail=f"PIDs={list(pids)}" + (" [Protected]" if prot else ""),
            found_count=len(matches),
            remaining_count=len(matches),
            protected=prot,
            pids=pids,
            elapsed_ms=elapsed,
        )

    def status(self) -> NonDisplayResult:
        t0 = time.perf_counter()
        snap = self.snapshot()
        top_user = [
            f"{a.exe}×{a.count}"
            for a in snap.apps
            if a.visible_windows > 0 and not a.protected
        ][:6]
        summary = (
            f"Non-Display Manager: {snap.total_processes} processes across {snap.total_apps} apps "
            f"({snap.total_windows} visible windows, {snap.protected_count} self/OS protected)"
        )
        detail = ("Active apps: " + ", ".join(top_user)) if top_user else "No unprotected windowed apps running"
        return NonDisplayResult(
            matched=True,
            ok=True,
            action="status",
            summary=summary,
            detail=detail,
            found_count=snap.total_processes,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    def _find_launch_exe(self, target: str) -> tuple[str | None, dict[str, Any]]:
        clean = " ".join((target or "").strip().lower().split())
        spec = BG_APP_CATALOG.get(clean, {})
        exe_name = str(spec.get("exe") or "").strip()
        if exe_name:
            found = shutil.which(exe_name)
            if found:
                return found, spec
        for cand in spec.get("candidates", ()):
            expanded = os.path.expandvars(cand)
            if Path(expanded).is_file():
                return expanded, spec
        # Also allow safe single-token .exe present on PATH if not already catalogued
        if re.fullmatch(r"[a-z0-9._-]{2,48}", clean):
            probe = clean if clean.endswith(".exe") else f"{clean}.exe"
            found = shutil.which(probe)
            if found:
                return found, {"label": _display_name_for_exe(probe), "exe": probe}
        return None, spec

    def launch_background(self, target: str, *, hidden: bool = False) -> NonDisplayResult:
        """Start an application minimized/hidden in the background without stealing focus."""
        t0 = time.perf_counter()
        if sys.platform != "win32":
            return NonDisplayResult(
                matched=True,
                ok=False,
                action="launch_background",
                summary=f"Background launch is Windows-only ({target})",
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        exe_path, spec = self._find_launch_exe(target)
        label = str(spec.get("label") or target)
        if not exe_path:
            return NonDisplayResult(
                matched=True,
                ok=False,
                action="launch_background",
                summary=f"Could not locate {label} for background launch",
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= STARTF_USESHOWWINDOW
            si.wShowWindow = SW_HIDE if hidden else SW_SHOWMINNOACTIVE
            flags = DETACHED_PROCESS | CREATE_NO_WINDOW if hidden or spec.get("console") else 0
            proc = subprocess.Popen(
                [exe_path],
                startupinfo=si,
                creationflags=flags,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
            elapsed = (time.perf_counter() - t0) * 1000.0
            mode_tag = "hidden" if hidden else "minimized/no-focus"
            self._emit("launch", {"target": label, "pid": proc.pid, "exe": exe_path, "hidden": hidden})
            return NonDisplayResult(
                matched=True,
                ok=True,
                action="launch_background",
                summary=f"Started {label} in background ({mode_tag}, PID {proc.pid})",
                detail=exe_path,
                pids=(proc.pid,),
                elapsed_ms=elapsed,
            )
        except Exception as exc:
            return NonDisplayResult(
                matched=True,
                ok=False,
                action="launch_background",
                summary=f"Background launch failed for {label}: {exc}",
                detail=str(exc),
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

    def stop_app(self, target: str | int, *, force: bool = False, silent: bool = False) -> NonDisplayResult:
        """Accurately stop matching background/windowed app instances while protecting SkyBlitz & OS.

        When ``silent=True`` ("Silent End Task"), SkyBlitz skips ``WM_CLOSE`` completely
        and terminates the matching PID(s) and child process tree directly in the
        background—zero popup dialogs, zero window focus change.
        """
        t0 = time.perf_counter()
        action_name = "silent_end_task" if silent else "stop_app"
        if isinstance(target, int) or (isinstance(target, str) and target.strip().isdigit()):
            target_pid = int(target)
            snap = self.snapshot()
            matched_proc = next((p for p in snap.processes if p.pid == target_pid), None)
            exe_name = matched_proc.exe if matched_proc else ""
            if is_protected_process(target_pid, exe_name):
                return NonDisplayResult(
                    matched=True,
                    ok=False,
                    action=action_name,
                    summary=f"Protected: cannot stop SkyBlitz or critical OS process (PID {target_pid})",
                    detail="Self-protection active",
                    found_count=1 if matched_proc else 0,
                    remaining_count=1 if matched_proc else 0,
                    protected=True,
                    pids=(target_pid,),
                    elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                )
            pids_to_stop = (target_pid,)
            label = exe_name or f"PID {target_pid}"
        else:
            label = str(target).strip()
            if is_protected_name(label):
                return NonDisplayResult(
                    matched=True,
                    ok=False,
                    action=action_name,
                    summary=f"Protected: SkyBlitz refuses to stop '{label}' (self & OS safety guard)",
                    detail="Self-protection lock active",
                    protected=True,
                    elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                )
            exes = {e.lower() for e in _resolve_target_exes(label)}
            if any(is_protected_name(e) for e in exes):
                return NonDisplayResult(
                    matched=True,
                    ok=False,
                    action=action_name,
                    summary=f"Protected: refused to stop '{label}'",
                    detail="Self-protection lock active",
                    protected=True,
                    elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                )
            snap = self.snapshot()
            safe_matches = [
                p for p in snap.processes
                if p.exe.lower() in exes and not is_protected_process(p.pid, p.exe)
            ]
            pids_to_stop = tuple(p.pid for p in safe_matches)

        found_count = len(pids_to_stop)
        if found_count == 0:
            return NonDisplayResult(
                matched=True,
                ok=False,
                action=action_name,
                summary=f"No running instances found for {label}",
                found_count=0,
                stopped_count=0,
                remaining_count=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if sys.platform != "win32":
            return NonDisplayResult(
                matched=True,
                ok=False,
                action=action_name,
                summary="Stopping Windows processes is only supported on Windows",
                found_count=found_count,
                remaining_count=found_count,
                pids=pids_to_stop,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostMessageW.restype = wintypes.BOOL
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

        target_pid_set = set(pids_to_stop) - protected_pids()
        reap = reap_target_processes(
            target_pids=target_pid_set,
            protected_pids_fn=protected_pids,
            is_protected_name_fn=is_protected_name,
            windows_provider=self._window_provider,
            force=force or silent,
            silent=silent,
        )
        if reap.protected:
            return NonDisplayResult(
                matched=True,
                ok=False,
                action=action_name,
                summary=f"Protected: cannot stop '{label}' (self & OS safety guard)",
                detail=reap.detail,
                found_count=reap.found,
                remaining_count=reap.remaining,
                protected=True,
                pids=reap.pids,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        elapsed = (time.perf_counter() - t0) * 1000.0
        self._emit(
            "silent_end_task" if silent else "stop",
            {
                "target": label,
                "found": reap.found,
                "stopped": reap.stopped,
                "remaining": reap.remaining,
                "pids": list(reap.pids),
                "silent": silent,
            },
        )
        pid_preview = ", ".join(str(p) for p in reap.pids[:6])
        if len(reap.pids) > 6:
            pid_preview += f", +{len(reap.pids) - 6} more"
        verb = "Silently ended" if silent else "Stopped"
        return NonDisplayResult(
            matched=True,
            ok=reap.stopped > 0,
            action=action_name,
            summary=f"{verb} {reap.stopped}/{reap.found} instance(s) of {label} (remaining: {reap.remaining})",
            detail=f"PIDs: {pid_preview} · {reap.detail}" if pid_preview else reap.detail,
            found_count=reap.found,
            stopped_count=reap.stopped,
            remaining_count=reap.remaining,
            pids=reap.pids,
            elapsed_ms=elapsed,
        )

    def silent_end_task(self, target: str | int) -> NonDisplayResult:
        """Silently end a task by app name, exe, or PID without touching foreground windows."""
        return self.stop_app(target, force=True, silent=True)

    def window_action(self, target: str, op: str) -> NonDisplayResult:
        """Send minimize / hide / show_background / close to windows without mouse/display capture."""
        t0 = time.perf_counter()
        if is_protected_name(target):
            return NonDisplayResult(
                matched=True,
                ok=False,
                action=f"window_{op}",
                summary=f"Protected: cannot {op} '{target}'",
                protected=True,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        if sys.platform != "win32":
            return NonDisplayResult(
                matched=True,
                ok=False,
                action=f"window_{op}",
                summary="Background window control is only supported on Windows",
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        exes = {e.lower() for e in _resolve_target_exes(target)}
        snap = self.snapshot()
        pids = {p.pid for p in snap.processes if p.exe.lower() in exes and not p.protected}
        if not pids:
            return NonDisplayResult(
                matched=True,
                ok=False,
                action=f"window_{op}",
                summary=f"No running unprotected windows found for {target}",
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindowAsync.restype = wintypes.BOOL
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostMessageW.restype = wintypes.BOOL

        acted = 0
        for w in self._window_provider():
            if w.pid not in pids or (not w.title and not w.visible):
                continue
            if op == "minimize":
                acted += int(bool(user32.ShowWindowAsync(w.hwnd, SW_MINIMIZE)))
            elif op == "maximize":
                user32.ShowWindowAsync(w.hwnd, SW_RESTORE)
                acted += int(bool(user32.ShowWindowAsync(w.hwnd, SW_MAXIMIZE)))
            elif op == "restore":
                acted += int(bool(user32.ShowWindowAsync(w.hwnd, SW_RESTORE)))
            elif op == "hide":
                acted += int(bool(user32.ShowWindowAsync(w.hwnd, SW_HIDE)))
            elif op == "show_background":
                acted += int(bool(user32.ShowWindowAsync(w.hwnd, SW_SHOWMINNOACTIVE)))
            elif op == "close":
                acted += int(bool(user32.PostMessageW(w.hwnd, WM_CLOSE, 0, 0)))

        return NonDisplayResult(
            matched=True,
            ok=acted > 0,
            action=f"window_{op}",
            summary=f"Applied background {op} to {acted} window(s) of {target}",
            found_count=len(pids),
            stopped_count=acted,
            pids=tuple(pids),
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )


# ------------------------------------------------------- Natural Language Parser

_BG_STATUS_RE = re.compile(
    r"^(?:(?:non[\s-]*display|background|bg|headless)\s+(?:status|apps|processes|list|task\s*manager|taskmgr)"
    r"|list\s+(?:background|running)\s+apps"
    r"|(?:open|show)\s+(?:background|non[\s-]*display)\s+(?:manager|task\s*manager))$",
    re.IGNORECASE,
)

_BG_COUNT_RE = re.compile(
    r"^(?:(?:bg|background)\s+)?(?:count|how\s+many)\s+(.+?)(?:\s+(?:running|instances|apps?))?$",
    re.IGNORECASE,
)

_BG_OPEN_RE = re.compile(
    r"^(?:(?:bg|background|headless|non[\s-]*display)\s+(?:open|launch|start)\s+(.+)"
    r"|(?:open|launch|start)\s+(.+?)\s+(?:in\s+(?:the\s+)?(?:background|bg|hidden|non[\s-]*display)))$",
    re.IGNORECASE,
)

_BG_STOP_RE = re.compile(
    r"^(?:(?:silent(?:ly)?\s+)?(?:bg|background|headless|non[\s-]*display)\s+(?:stop|close|kill|quit|exit|end(?:\s+task)?|terminate|force\s+close)\s+(.+)"
    r"|silent(?:ly)?\s+(?:end\s+task|end|stop|close|kill|quit|terminate|force\s+close)\s+(.+)"
    r"|(?:stop|close|kill|quit|exit|end(?:\s+task)?|terminate|force\s+close)\s+(.+?)\s+(?:silently|in\s+(?:the\s+)?(?:background|bg|non[\s-]*display)(?:\s+silently)?|without\s+(?:opening|showing|closing)\s+(?:the\s+)?window)"
    r"|(?:end\s+task|terminate|force\s+close)\s+(.+)"
    r"|(?:stop|kill|quit|close|turn\s+off)\s+(skyblitz|freefall|self|myself|this\s+app))$",
    re.IGNORECASE,
)

_BG_WIN_OP_RE = re.compile(
    r"^(?:(?:bg|background)\s+(minimize|maximize|restore|hide)\s+(?:the\s+)?(.+?)(?:\s+window)?"
    r"|(minimize|maximize|restore|hide)\s+(?:the\s+)?(.+?)(?:\s+window)?(?:\s+in\s+(?:the\s+)?(?:background|bg)))$",
    re.IGNORECASE,
)
_DIRECT_WIN_OP_RE = re.compile(
    r"^(maximize|restore)\s+(?:the\s+)?(.+?)(?:\s+window)?$",
    re.IGNORECASE,
)


def parse_non_display_command(text: str) -> dict[str, Any] | None:
    if not isinstance(text, str):
        return None
    norm = " ".join(text.strip().rstrip(".!?").split())
    if not norm or len(norm) > 160:
        return None

    if _BG_STATUS_RE.match(norm):
        return {"kind": "non_display", "op": "status", "summary": "Checked non-display background apps"}

    m = _BG_COUNT_RE.match(norm)
    if m:
        target = m.group(1).strip().strip("\"'")
        if target:
            return {
                "kind": "non_display",
                "op": "count",
                "target": target,
                "summary": f"Counted background instances of {target}",
            }

    m = _BG_OPEN_RE.match(norm)
    if m:
        target = (m.group(1) or m.group(2) or "").strip().strip("\"'")
        hidden = "hidden" in norm.lower()
        if target:
            return {
                "kind": "non_display",
                "op": "launch_background",
                "target": target,
                "hidden": hidden,
                "summary": f"Launched {target} in background",
            }

    m = _BG_STOP_RE.match(norm)
    if m:
        target = (m.group(1) or m.group(2) or m.group(3) or m.group(4) or m.group(5) or "").strip().strip("\"'")
        # Strip optional leading "pid " so "silent end task pid 1234" works cleanly
        if re.match(r"^pid\s+\d+$", target, re.IGNORECASE):
            target = target.split()[-1]
        low_n = norm.lower()
        silent = any(tok in low_n for tok in ("silent", "end task", "without opening", "without showing", "without closing"))
        force = silent or any(tok in low_n for tok in ("kill", "terminate", "force close"))
        if target:
            return {
                "kind": "non_display",
                "op": "silent_end_task" if silent else "stop_app",
                "target": target,
                "force": force,
                "silent": silent,
                "summary": (
                    f"Silently ended task {target} in BG Manager"
                    if silent
                    else f"Stopped {target} in background"
                ),
            }

    m = _BG_WIN_OP_RE.match(norm)
    if m:
        op = (m.group(1) or m.group(3) or "minimize").lower()
        target = (m.group(2) or m.group(4) or "").strip().strip("\"'")
        if target:
            return {
                "kind": "non_display",
                "op": "window_action",
                "win_op": op,
                "target": target,
                "summary": f"Background {op} {target}",
            }

    m = _DIRECT_WIN_OP_RE.match(norm)
    if m:
        op = m.group(1).lower()
        target = m.group(2).strip().strip("\"'")
        if target and target.lower() not in {"window", "this window", "it", "app"}:
            return {
                "kind": "non_display",
                "op": "window_action",
                "win_op": op,
                "target": target,
                "summary": f"{op.title()}d {target}",
            }

    return None


def execute_non_display_action(
    action: dict[str, Any],
    manager: NonDisplayManager | None = None,
) -> NonDisplayResult:
    mgr = manager or get_non_display_manager()
    op = str(action.get("op") or "")
    if op == "status":
        return mgr.status()
    if op == "count":
        return mgr.count_app(str(action.get("target") or ""))
    if op == "launch_background":
        return mgr.launch_background(str(action.get("target") or ""), hidden=bool(action.get("hidden", False)))
    if op == "silent_end_task":
        return mgr.silent_end_task(str(action.get("target") or ""))
    if op == "stop_app":
        return mgr.stop_app(
            str(action.get("target") or ""),
            force=bool(action.get("force", False)),
            silent=bool(action.get("silent", False)),
        )
    if op == "window_action":
        return mgr.window_action(str(action.get("target") or ""), str(action.get("win_op") or "minimize"))
    return NonDisplayResult(matched=False, ok=False, action=op or "unknown", summary=f"Unsupported op: {op}")


def execute_non_display_command(
    text: str,
    manager: NonDisplayManager | None = None,
) -> NonDisplayResult:
    act = parse_non_display_command(text)
    if act is None:
        return NonDisplayResult(matched=False, ok=False, action="none", summary="")
    return execute_non_display_action(act, manager=manager)


_MGR_LOCK = threading.Lock()
_MGR_SINGLETON: NonDisplayManager | None = None


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


def system_resource_usage() -> dict[str, float]:
    """Return lightweight RAM usage stats (GB used, GB total, percent) on Windows."""
    if sys.platform != "win32":
        return {"ram_used_gb": 0.0, "ram_total_gb": 0.0, "ram_pct": 0.0}
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        ms = _MEMORYSTATUSEX()
        ms.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if not kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
            return {"ram_used_gb": 0.0, "ram_total_gb": 0.0, "ram_pct": 0.0}
        total = float(ms.ullTotalPhys) / (1024.0**3)
        avail = float(ms.ullAvailPhys) / (1024.0**3)
        used = max(0.0, total - avail)
        return {
            "ram_used_gb": round(used, 1),
            "ram_total_gb": round(total, 1),
            "ram_pct": float(ms.dwMemoryLoad),
        }
    except Exception:
        return {"ram_used_gb": 0.0, "ram_total_gb": 0.0, "ram_pct": 0.0}


def get_non_display_manager() -> NonDisplayManager:
    global _MGR_SINGLETON
    with _MGR_LOCK:
        if _MGR_SINGLETON is None:
            _MGR_SINGLETON = NonDisplayManager()
        return _MGR_SINGLETON


__all__ = [
    "AppGroup",
    "BG_APP_CATALOG",
    "BackgroundSnapshot",
    "NonDisplayManager",
    "NonDisplayResult",
    "PROTECTED_ALIASES",
    "PROTECTED_EXES",
    "ProcessInfo",
    "WindowEntry",
    "execute_non_display_action",
    "execute_non_display_command",
    "get_non_display_manager",
    "is_protected_name",
    "is_protected_process",
    "parse_non_display_command",
    "protected_pids",
    "register_protected_pid",
    "system_resource_usage",
    "unregister_protected_pid",
]
