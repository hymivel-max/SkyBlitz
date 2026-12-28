"""Deterministic compound action compiler & executor (<400 ms, zero LLM).

Handles multi-step user requests cleanly with verified window readiness and focus:
- ``open notepad and type hello world`` / ``open notepad, type hi and press enter``
- ``open brave and search youtube for lofi`` / ``open brave and play ... on youtube``
- ``open chrome and google ...`` / ``open edge and visit ...``
- ``type "..."`` into an already-focused / restored target window (never SkyBlitz)
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import quote_plus

from ..act.events import OSEvent, type_chunks
from ..act.win_window_ops import (
    get_foreground_hwnd,
    is_focus_ready_for_typing,
    release_stuck_modifiers,
    smart_focus_window,
    wait_for_app_window,
)

# Browser executables that accept URL arguments directly
_BROWSER_SPECS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "brave": (
        "Brave Browser",
        "brave.exe",
        (
            r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe",
        ),
    ),
    "brave browser": (
        "Brave Browser",
        "brave.exe",
        (
            r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe",
        ),
    ),
    "chrome": (
        "Google Chrome",
        "chrome.exe",
        (
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
        ),
    ),
    "google chrome": (
        "Google Chrome",
        "chrome.exe",
        (
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
        ),
    ),
    "edge": (
        "Microsoft Edge",
        "msedge.exe",
        (
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        ),
    ),
    "microsoft edge": (
        "Microsoft Edge",
        "msedge.exe",
        (
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        ),
    ),
    "firefox": (
        "Firefox",
        "firefox.exe",
        (
            r"%ProgramFiles%\Mozilla Firefox\firefox.exe",
            r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe",
        ),
    ),
}

_TYPING_APPS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "notepad": ("Notepad", "notepad.exe", (r"%SystemRoot%\System32\notepad.exe",)),
    "cmd": ("Command Prompt", "cmd.exe", (r"%SystemRoot%\System32\cmd.exe",)),
    "command prompt": ("Command Prompt", "cmd.exe", (r"%SystemRoot%\System32\cmd.exe",)),
    "powershell": (
        "PowerShell",
        "powershell.exe",
        (r"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe",),
    ),
    "terminal": ("Windows Terminal", "wt.exe", (r"%LocalAppData%\Microsoft\WindowsApps\wt.exe",)),
    "vscode": (
        "VS Code",
        "Code.exe",
        (
            r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe",
            r"%ProgramFiles%\Microsoft VS Code\Code.exe",
        ),
    ),
}

# Patterns
_BROWSER_PAT = r"(brave(?:\s+browser)?|chrome|google\s+chrome|edge|microsoft\s+edge|firefox)"

_OPEN_AND_TYPE_RE = re.compile(
    r"^(?:open|launch|start|switch\s+to)\s+(?:the\s+)?(notepad|cmd|command\s+prompt|powershell|terminal|vscode)"
    r"(?:\s*(?:,\s*(?:and\s+)?(?:then\s+)?|\s+and\s+(?:then\s+)?|\s+then\s+)(?:type|write|enter)\s+(.+))$",
    re.IGNORECASE | re.DOTALL,
)

_BROWSER_YT_SEARCH_RE = re.compile(
    rf"^(?:open|launch|start)\s+(?:the\s+)?{_BROWSER_PAT}"
    r"\s+(?:and\s+(?:then\s+)?)?(?:(?:open|go\s+to|visit)\s+(?:youtube|yt)\s+(?:and\s+(?:then\s+)?)?)?"
    r"(?:search|find|look\s+up|play|watch)\s+(?:(?:on|in)\s+)?(?:(?:youtube|yt)\s+)?(?:for\s+)?(.+)$",
    re.IGNORECASE,
)

_BROWSER_GOOGLE_VERB_RE = re.compile(
    rf"^(?:open|launch|start)\s+(?:the\s+)?{_BROWSER_PAT}"
    r"\s+(?:and\s+(?:then\s+)?)?google(?:\s+(?:for|search))?\s+(.+)$",
    re.IGNORECASE,
)

_BROWSER_SITE_SEARCH_RE = re.compile(
    rf"^(?:open|launch|start)\s+(?:the\s+)?{_BROWSER_PAT}"
    r"\s+(?:and\s+(?:then\s+)?)?(?:(?:open|go\s+to|visit)\s+)?(youtube|yt|google)\s+"
    r"(?:and\s+(?:then\s+)?)?(?:search(?:\s+for)?|find|look\s+up|play|watch)\s+(.+)$",
    re.IGNORECASE,
)

_BROWSER_OPEN_SITE_RE = re.compile(
    rf"^(?:open|launch|start)\s+(?:the\s+)?{_BROWSER_PAT}"
    r"\s+(?:and\s+(?:then\s+)?)?(?:open|go\s+to|visit|navigate\s+to)\s+(youtube|yt|google|github|gmail)$",
    re.IGNORECASE,
)

_DIRECT_TYPE_RE = re.compile(
    r"^(?:type|write)\s+[\"'](.+)[\"'](?:\s+and\s+(?:press\s+)?(enter|return))?$",
    re.IGNORECASE | re.DOTALL,
)


def _resolve_exe(exe_name: str, candidates: tuple[str, ...]) -> str | None:
    found = shutil.which(exe_name)
    if found:
        return found
    for c in candidates:
        p = Path(_expand(c) if sys.platform == "win32" else c)
        if p.is_file():
            return str(p)
    return None


def _expand(raw: str) -> str:
    import os

    return os.path.expandvars(raw)


@dataclass(frozen=True)
class CompoundOutcome:
    matched: bool
    ok: bool
    summary: str
    detail: str = ""
    elapsed_ms: float = 0.0


def match_compound_plan(text: str) -> dict[str, Any] | None:
    if not isinstance(text, str):
        return None
    clean = " ".join(text.strip().split())
    if not clean or len(clean) > 500:
        return None

    m = _OPEN_AND_TYPE_RE.match(clean)
    if m:
        app = m.group(1).lower()
        body = m.group(2).strip()
        press_enter = False
        if re.search(r"\s+and\s+(?:press|hit)\s+(?:enter|return)$", body, re.I):
            body = re.sub(r"\s+and\s+(?:press|hit)\s+(?:enter|return)$", "", body, flags=re.I).strip()
            press_enter = True
        body = body.strip("\"'")
        if body:
            return {
                "kind": "compound",
                "op": "open_and_type",
                "app": app,
                "text": body,
                "press_enter": press_enter,
                "summary": f"Opening {app} and typing {len(body)} chars",
            }

    m = _BROWSER_SITE_SEARCH_RE.match(clean)
    if m:
        browser = m.group(1).lower()
        site = m.group(2).lower()
        query = m.group(3).strip().strip("\"'")
        # Strip trailing "on youtube" if user duplicated
        query = re.sub(r"\s+(?:on|in)\s+(?:youtube|yt)$", "", query, flags=re.I).strip()
        if query:
            if site in ("youtube", "yt"):
                url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
            else:
                url = f"https://www.google.com/search?q={quote_plus(query)}"
            return {
                "kind": "compound",
                "op": "browser_url",
                "browser": browser,
                "url": url,
                "summary": f"Opening {browser} and searching {site} for {query!r}",
            }

    m = _BROWSER_YT_SEARCH_RE.match(clean)
    if m:
        browser = m.group(1).lower()
        query = m.group(2).strip().strip("\"'")
        if query and ("youtube" in clean.lower() or "yt" in clean.lower() or "play" in clean.lower() or "watch" in clean.lower()):
            query = re.sub(r"\s+(?:on|in)\s+(?:youtube|yt)$", "", query, flags=re.I).strip()
            url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
            return {
                "kind": "compound",
                "op": "browser_url",
                "browser": browser,
                "url": url,
                "summary": f"Opening {browser} and searching YouTube for {query!r}",
            }

    m = _BROWSER_GOOGLE_VERB_RE.match(clean)
    if m:
        browser = m.group(1).lower()
        query = m.group(2).strip().strip("\"'")
        if query:
            return {
                "kind": "compound",
                "op": "browser_url",
                "browser": browser,
                "url": f"https://www.google.com/search?q={quote_plus(query)}",
                "summary": f"Opening {browser} and Googling {query!r}",
            }

    m = _BROWSER_OPEN_SITE_RE.match(clean)
    if m:
        browser = m.group(1).lower()
        site = m.group(2).lower()
        site_urls = {
            "youtube": "https://www.youtube.com",
            "yt": "https://www.youtube.com",
            "google": "https://www.google.com",
            "github": "https://github.com",
            "gmail": "https://mail.google.com",
        }
        return {
            "kind": "compound",
            "op": "browser_url",
            "browser": browser,
            "url": site_urls[site],
            "summary": f"Opening {site} in {browser}",
        }

    m = _DIRECT_TYPE_RE.match(clean)
    if m:
        body = m.group(1)
        press_enter = bool(m.group(2))
        if body:
            return {
                "kind": "compound",
                "op": "direct_type",
                "text": body,
                "press_enter": press_enter,
                "summary": f"Typed {len(body)} chars",
            }

    return None


def _type_verified(
    text: str,
    *,
    press_enter: bool = False,
    target_hwnd: int | None = None,
    own_hwnds: Iterable[int] = (),
    backend: Any | None = None,
) -> tuple[bool, str]:
    if sys.platform != "win32" and backend is None:
        return False, "Typing is only supported on Windows"
    if target_hwnd is not None:
        smart_focus_window(target_hwnd, exclude_hwnds=own_hwnds, wait_s=0.4)
    fg = get_foreground_hwnd()
    ready, reason = is_focus_ready_for_typing(fg, exclude_hwnds=own_hwnds)
    if not ready:
        return False, f"Typing aborted ({reason}): no editable target window in focus"

    if backend is None:
        from ..act.windows import WindowsBackend

        wb = WindowsBackend()
    else:
        wb = backend

    release_stuck_modifiers()
    for chunk in type_chunks(text):
        # Verify foreground did not drop back to SkyBlitz mid-typing
        if sys.platform == "win32" and own_hwnds:
            cur_fg = get_foreground_hwnd()
            if cur_fg in {int(h) for h in own_hwnds if h}:
                return False, "Typing interrupted: focus returned to SkyBlitz"
        wb.post(OSEvent(kind="unicode", text=chunk))
    if press_enter:
        wb.post(OSEvent(kind="key_down", key="return"))
        wb.post(OSEvent(kind="key_up", key="return"))
    return True, f"Typed {len(text)} char(s)"


def execute_compound_plan(
    plan: dict[str, Any],
    *,
    own_hwnds: Iterable[int] = (),
    saved_target_hwnd: int | None = None,
    backend: Any | None = None,
) -> tuple[bool, str]:
    op = str(plan.get("op") or "")
    if op == "browser_url":
        if sys.platform != "win32":
            return False, "Windows browser launch unsupported off-Windows"
        browser_key = str(plan["browser"])
        url = str(plan["url"])
        label, exe_name, candidates = _BROWSER_SPECS[browser_key]
        exe_path = _resolve_exe(exe_name, candidates)
        if not exe_path:
            return False, f"Could not find {label} ({exe_name})"
        proc = subprocess.Popen([exe_path, url], close_fds=True)
        hwnd = wait_for_app_window(pid=proc.pid, exe=exe_name, exclude_hwnds=own_hwnds, timeout_s=2.2)
        return True, f"{label} opened {url}" + (f" (hwnd={hwnd})" if hwnd else "")

    if op == "open_and_type":
        if sys.platform != "win32" and backend is None:
            return False, "Windows open+type unsupported off-Windows"
        app_key = str(plan["app"])
        text = str(plan["text"])
        press_enter = bool(plan.get("press_enter", False))
        label, exe_name, candidates = _TYPING_APPS[app_key]
        exe_path = _resolve_exe(exe_name, candidates)
        if not exe_path:
            return False, f"Could not find {label} ({exe_name})"
        from ..act.win_window_ops import find_app_windows

        before_wins = find_app_windows(exe=exe_name, exclude_hwnds=own_hwnds)
        proc = subprocess.Popen([exe_path], close_fds=True)
        hwnd = wait_for_app_window(
            pid=proc.pid,
            exe=exe_name,
            exclude_hwnds=own_hwnds,
            baseline_hwnds=before_wins,
            timeout_s=2.8,
        )
        if hwnd is None:
            return False, f"Opened {label} but its window did not become ready for typing"
        # Short UI settle for modern Win11 Notepad tab/editor focus initialization
        time.sleep(0.12)
        return _type_verified(
            text,
            press_enter=press_enter,
            target_hwnd=hwnd,
            own_hwnds=own_hwnds,
            backend=backend,
        )

    if op == "direct_type":
        return _type_verified(
            str(plan["text"]),
            press_enter=bool(plan.get("press_enter", False)),
            target_hwnd=saved_target_hwnd,
            own_hwnds=own_hwnds,
            backend=backend,
        )

    return False, f"Unknown compound op: {op}"


__all__ = [
    "CompoundOutcome",
    "execute_compound_plan",
    "match_compound_plan",
]
