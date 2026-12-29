"""Ultra-fast local Windows instant and compound action matcher/executor.

Handles common requests locally in under 50 ms with zero LLM round-trips:
- Named websites, explicit http(s) URLs, and valid bare domains
- Compound YouTube/Google searches ("open youtube and play ...", "google ...")
- Allowlisted local Windows apps and shell targets (no arbitrary shell strings)
- Known user folders and explicit existing directory paths (never executables)
- Media/system keys via Win32 SendInput / keybd_event
- Safe chained instant actions ("open youtube and open notepad", "a; b")
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from .._win32 import OUR_TAG
from ..open_links import FILE_LIKE_TLDS, MAX_LINK_CHARS, instant_link, link_error
from .compound_planner import execute_compound_plan, match_compound_plan
from .non_display_manager import execute_non_display_action, get_non_display_manager, parse_non_display_command
from .skyblitz_cursor import execute_cursor_action, parse_cursor_command

_OWN_HWNDS_FN: Any = None
_TARGET_HWND_FN: Any = None


def set_gui_window_context(
    *,
    own_hwnds_fn: Any = None,
    target_hwnd_fn: Any = None,
) -> None:
    """Register GUI window providers so fast actions never type into SkyBlitz."""
    global _OWN_HWNDS_FN, _TARGET_HWND_FN
    _OWN_HWNDS_FN = own_hwnds_fn
    _TARGET_HWND_FN = target_hwnd_fn

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)

MAX_CHAIN_STEPS = 4

SITES: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "yt": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "whatsapp": "https://web.whatsapp.com",
    "spotify": "https://open.spotify.com",
    "netflix": "https://www.netflix.com",
    "instagram": "https://www.instagram.com",
    "reddit": "https://www.reddit.com",
    "linkedin": "https://www.linkedin.com",
    "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com",
    "drive": "https://drive.google.com",
    "google drive": "https://drive.google.com",
    "docs": "https://docs.google.com",
    "google docs": "https://docs.google.com",
    "x": "https://x.com",
    "twitter": "https://x.com",
    "wikipedia": "https://www.wikipedia.org",
    "amazon": "https://www.amazon.com",
    "flipkart": "https://www.flipkart.com",
}

SITE_LABELS: dict[str, str] = {
    "youtube": "YouTube",
    "yt": "YouTube",
    "google": "Google",
    "gmail": "Gmail",
    "github": "GitHub",
    "chatgpt": "ChatGPT",
    "claude": "Claude",
    "whatsapp": "WhatsApp",
    "spotify": "Spotify",
    "netflix": "Netflix",
    "instagram": "Instagram",
    "reddit": "Reddit",
    "linkedin": "LinkedIn",
    "maps": "Google Maps",
    "google maps": "Google Maps",
    "drive": "Google Drive",
    "google drive": "Google Drive",
    "docs": "Google Docs",
    "google docs": "Google Docs",
    "x": "X",
    "twitter": "X",
    "wikipedia": "Wikipedia",
    "amazon": "Amazon",
    "flipkart": "Flipkart",
}

# Strict allowlist: no arbitrary command strings or shell=True execution.
APPS: dict[str, dict[str, Any]] = {
    "notepad": {"label": "Notepad", "exe": "notepad.exe", "console": False},
    "calculator": {"label": "Calculator", "exe": "calc.exe", "console": False},
    "calc": {"label": "Calculator", "exe": "calc.exe", "console": False},
    "cmd": {"label": "Command Prompt", "exe": "cmd.exe", "console": True},
    "command prompt": {"label": "Command Prompt", "exe": "cmd.exe", "console": True},
    "powershell": {"label": "PowerShell", "exe": "powershell.exe", "console": True},
    "terminal": {"label": "Terminal", "exe": "wt.exe", "fallback_exe": "powershell.exe", "console": True},
    "windows terminal": {"label": "Windows Terminal", "exe": "wt.exe", "fallback_exe": "powershell.exe", "console": True},
    "explorer": {"label": "File Explorer", "exe": "explorer.exe", "console": False},
    "file explorer": {"label": "File Explorer", "exe": "explorer.exe", "console": False},
    "files": {"label": "File Explorer", "exe": "explorer.exe", "console": False},
    "settings": {"label": "Settings", "uri": "ms-settings:", "console": False},
    "windows settings": {"label": "Settings", "uri": "ms-settings:", "console": False},
    "task manager": {"label": "Task Manager", "exe": "taskmgr.exe", "console": False},
    "taskmgr": {"label": "Task Manager", "exe": "taskmgr.exe", "console": False},
    "device manager": {"label": "Device Manager", "exe": "devmgmt.msc", "console": False},
    "devmgmt": {"label": "Device Manager", "exe": "devmgmt.msc", "console": False},
    "control panel": {"label": "Control Panel", "exe": "control.exe", "console": False},
    "services": {"label": "Services", "exe": "services.msc", "console": False},
    "disk management": {"label": "Disk Management", "exe": "diskmgmt.msc", "console": False},
    "network connections": {"label": "Network Connections", "exe": "ncpa.cpl", "console": False},
    "paint": {"label": "Paint", "exe": "mspaint.exe", "console": False},
    "ms paint": {"label": "Paint", "exe": "mspaint.exe", "console": False},
    "mspaint": {"label": "Paint", "exe": "mspaint.exe", "console": False},
    "chrome": {
        "label": "Google Chrome",
        "exe": "chrome.exe",
        "candidates": (
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
        ),
        "console": False,
    },
    "google chrome": {
        "label": "Google Chrome",
        "exe": "chrome.exe",
        "candidates": (
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
        ),
        "console": False,
    },
    "edge": {
        "label": "Microsoft Edge",
        "exe": "msedge.exe",
        "candidates": (
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        ),
        "console": False,
    },
    "microsoft edge": {
        "label": "Microsoft Edge",
        "exe": "msedge.exe",
        "candidates": (
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        ),
        "console": False,
    },
    "firefox": {
        "label": "Firefox",
        "exe": "firefox.exe",
        "candidates": (
            r"%ProgramFiles%\Mozilla Firefox\firefox.exe",
            r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe",
        ),
        "console": False,
    },
    "brave": {
        "label": "Brave Browser",
        "exe": "brave.exe",
        "candidates": (
            r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe",
        ),
        "console": False,
    },
    "brave browser": {
        "label": "Brave Browser",
        "exe": "brave.exe",
        "candidates": (
            r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe",
        ),
        "console": False,
    },
    "web browser": {
        "label": "Web Browser",
        "uri": "https://www.google.com",
    },
    "browser": {
        "label": "Web Browser",
        "uri": "https://www.google.com",
    },
    "utorrent": {
        "label": "uTorrent",
        "exe": "uTorrent.exe",
        "candidates": (
            r"%APPDATA%\uTorrent\uTorrent.exe",
            r"%ProgramFiles%\uTorrent\uTorrent.exe",
            r"%ProgramFiles(x86)%\uTorrent\uTorrent.exe",
        ),
        "console": False,
    },
    "vscode": {
        "label": "VS Code",
        "exe": "code",
        "candidates": (
            r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe",
            r"%ProgramFiles%\Microsoft VS Code\Code.exe",
        ),
        "console": False,
    },
    "vs code": {
        "label": "VS Code",
        "exe": "code",
        "candidates": (
            r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe",
            r"%ProgramFiles%\Microsoft VS Code\Code.exe",
        ),
        "console": False,
    },
    "code": {
        "label": "VS Code",
        "exe": "code",
        "candidates": (
            r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe",
            r"%ProgramFiles%\Microsoft VS Code\Code.exe",
        ),
        "console": False,
    },
    "visual studio code": {
        "label": "VS Code",
        "exe": "code",
        "candidates": (
            r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe",
            r"%ProgramFiles%\Microsoft VS Code\Code.exe",
        ),
        "console": False,
    },
    "spotify": {
        "label": "Spotify",
        "exe": "Spotify.exe",
        "candidates": (r"%AppData%\Spotify\Spotify.exe",),
        "uri": "spotify:",
        "fallback_url": "https://open.spotify.com",
        "console": False,
    },
}

FOLDERS: dict[str, str] = {
    "downloads": "Downloads",
    "documents": "Documents",
    "desktop": "Desktop",
    "pictures": "Pictures",
    "music": "Music",
    "videos": "Videos",
}

VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3

MEDIA_ACTIONS: dict[str, tuple[str, int, str]] = {
    "volume up": ("volume_up", VK_VOLUME_UP, "Turned volume up"),
    "turn up volume": ("volume_up", VK_VOLUME_UP, "Turned volume up"),
    "turn up the volume": ("volume_up", VK_VOLUME_UP, "Turned volume up"),
    "increase volume": ("volume_up", VK_VOLUME_UP, "Turned volume up"),
    "increase the volume": ("volume_up", VK_VOLUME_UP, "Turned volume up"),
    "volume higher": ("volume_up", VK_VOLUME_UP, "Turned volume up"),
    "raise volume": ("volume_up", VK_VOLUME_UP, "Turned volume up"),
    "louder": ("volume_up", VK_VOLUME_UP, "Turned volume up"),
    "volume down": ("volume_down", VK_VOLUME_DOWN, "Turned volume down"),
    "turn down volume": ("volume_down", VK_VOLUME_DOWN, "Turned volume down"),
    "turn down the volume": ("volume_down", VK_VOLUME_DOWN, "Turned volume down"),
    "decrease volume": ("volume_down", VK_VOLUME_DOWN, "Turned volume down"),
    "decrease the volume": ("volume_down", VK_VOLUME_DOWN, "Turned volume down"),
    "lower volume": ("volume_down", VK_VOLUME_DOWN, "Turned volume down"),
    "lower the volume": ("volume_down", VK_VOLUME_DOWN, "Turned volume down"),
    "quieter": ("volume_down", VK_VOLUME_DOWN, "Turned volume down"),
    "mute": ("mute", VK_VOLUME_MUTE, "Toggled mute"),
    "unmute": ("unmute", VK_VOLUME_MUTE, "Toggled mute"),
    "mute volume": ("mute", VK_VOLUME_MUTE, "Toggled mute"),
    "mute sound": ("mute", VK_VOLUME_MUTE, "Toggled mute"),
    "mute audio": ("mute", VK_VOLUME_MUTE, "Toggled mute"),
    "toggle mute": ("mute", VK_VOLUME_MUTE, "Toggled mute"),
    "play pause": ("play_pause", VK_MEDIA_PLAY_PAUSE, "Toggled play/pause"),
    "play/pause": ("play_pause", VK_MEDIA_PLAY_PAUSE, "Toggled play/pause"),
    "pause music": ("play_pause", VK_MEDIA_PLAY_PAUSE, "Toggled play/pause"),
    "pause playback": ("play_pause", VK_MEDIA_PLAY_PAUSE, "Toggled play/pause"),
    "pause audio": ("play_pause", VK_MEDIA_PLAY_PAUSE, "Toggled play/pause"),
    "pause media": ("play_pause", VK_MEDIA_PLAY_PAUSE, "Toggled play/pause"),
    "resume": ("play_pause", VK_MEDIA_PLAY_PAUSE, "Toggled play/pause"),
    "resume music": ("play_pause", VK_MEDIA_PLAY_PAUSE, "Toggled play/pause"),
    "resume playback": ("play_pause", VK_MEDIA_PLAY_PAUSE, "Toggled play/pause"),
    "resume media": ("play_pause", VK_MEDIA_PLAY_PAUSE, "Toggled play/pause"),
    "next track": ("next_track", VK_MEDIA_NEXT_TRACK, "Skipped to next track"),
    "next song": ("next_track", VK_MEDIA_NEXT_TRACK, "Skipped to next track"),
    "skip track": ("next_track", VK_MEDIA_NEXT_TRACK, "Skipped to next track"),
    "skip song": ("next_track", VK_MEDIA_NEXT_TRACK, "Skipped to next track"),
    "previous track": ("prev_track", VK_MEDIA_PREV_TRACK, "Went to previous track"),
    "prev track": ("prev_track", VK_MEDIA_PREV_TRACK, "Went to previous track"),
    "previous song": ("prev_track", VK_MEDIA_PREV_TRACK, "Went to previous track"),
    "prev song": ("prev_track", VK_MEDIA_PREV_TRACK, "Went to previous track"),
}

_POLITE_PREFIX_RE = re.compile(
    r"^(?:please\s+|can\s+you\s+(?:please\s+)?|could\s+you\s+(?:please\s+)?|hey\s+|hi\s+|just\s+)+",
    re.I,
)
_OPEN_VERB_RE = re.compile(
    r"^(?:open|launch|start|run|go\s+to|visit|navigate\s+to|pull\s+up|bring\s+up|show)\s+(?:up\s+|the\s+|my\s+)?(.+)$",
    re.I,
)
_WINDOWS_PATH_RE = re.compile(r"^[a-zA-Z]:[\\/]")
_HOME_PATH_RE = re.compile(r"^~(?:[\\/]|$)")
_NON_FAST_QUERY_RE = re.compile(
    r"\b(?:and\s+(?:then\s+)?(?:click|press|type|write|send|reply|summarize|read|copy|paste|download|save|delete|close|select|fill|submit|check|tell\s+me)|then\s+(?:click|press|type|write|send|reply|summarize|read|copy|paste|download|save|delete|close|select|fill|submit))\b",
    re.I,
)

# Compound search patterns (checked before chain splitting).
_YT_SEARCH_PATTERNS = (
    re.compile(r"^(?:open|go\s+to|visit|launch)\s+(?:youtube|yt)\s+(?:and\s+)?(?:then\s+)?(?:search(?:\s+for)?|find|look\s+up|play|watch)\s+(.+)$", re.I),
    re.compile(r"^play\s+(.+?)\s+(?:on|in)\s+(?:youtube|yt)$", re.I),
    re.compile(r"^(?:search|find|look\s+up)\s+(?:on\s+)?(?:youtube|yt)\s+for\s+(.+)$", re.I),
    re.compile(r"^(?:youtube|yt)\s+search(?:\s+for)?\s+(.+)$", re.I),
    re.compile(r"^(?:youtube|yt)\s+(.+)$", re.I),
)
_GOOGLE_SEARCH_PATTERNS = (
    re.compile(r"^(?:open|go\s+to|visit|launch)\s+google\s+(?:and\s+)?(?:then\s+)?(?:search(?:\s+for)?|find|look\s+up|google)\s+(.+)$", re.I),
    re.compile(r"^(?:search|look\s+up)\s+(?:on\s+)?google\s+for\s+(.+)$", re.I),
    re.compile(r"^google\s+search(?:\s+for)?\s+(.+)$", re.I),
    re.compile(r"^google\s+(.+)$", re.I),
    re.compile(r"^search\s+(?:the\s+web\s+)?for\s+(.+)$", re.I),
)
_CHAIN_SPLIT_RE = re.compile(r"\s*(?:;|\band\s+then\b|\band\b|,)\s*", re.I)


@dataclass
class FastActionResult:
    matched: bool
    ok: bool
    summary: str
    detail: str = ""
    elapsed_ms: float = 0.0
    kind: str = "instant"


_TRAILING_FILLER_RE = re.compile(
    r"\s+(?:right\s+now|now|quickly|fast|immediately|please|pls|asap)$",
    re.I,
)
_CLOSE_RE = re.compile(
    r"^(?:close|quit|exit|shut\s+down|kill|end\s+task|end|terminate|force\s+close|stop)\s+(?:the\s+|all\s+|every\s+){0,3}(.+?)(?:\s+(?:app|window|windows|program|process|task))?$",
    re.I,
)
_CLOSE_APPS: dict[str, tuple[str, ...]] = {
    "notepad": ("notepad.exe",),
    "powershell": ("powershell.exe", "pwsh.exe", "windowsterminal.exe"),
    "all powershell": ("powershell.exe", "pwsh.exe", "windowsterminal.exe"),
    "cmd": ("cmd.exe",),
    "command prompt": ("cmd.exe",),
    "terminal": ("windowsterminal.exe", "wt.exe", "powershell.exe", "pwsh.exe", "cmd.exe"),
    "windows terminal": ("windowsterminal.exe", "wt.exe"),
    "chrome": ("chrome.exe",),
    "google chrome": ("chrome.exe",),
    "brave": ("brave.exe",),
    "brave browser": ("brave.exe",),
    "edge": ("msedge.exe",),
    "microsoft edge": ("msedge.exe",),
    "firefox": ("firefox.exe",),
    "utorrent": ("utorrent.exe",),
    "calculator": ("calculatorapp.exe", "calc.exe", "win32calc.exe"),
    "calc": ("calculatorapp.exe", "calc.exe", "win32calc.exe"),
    "paint": ("mspaint.exe",),
    "vscode": ("code.exe",),
    "vs code": ("code.exe",),
    "code": ("code.exe",),
    "spotify": ("spotify.exe",),
}
# Instant zero-LLM Win32 hotkeys: phrase -> (label, tuple of VKs)
_INSTANT_HOTKEYS: dict[str, tuple[str, tuple[int, ...]]] = {
    "close window": ("Closed window", (0x12, 0x73)),        # Alt+F4
    "close this window": ("Closed window", (0x12, 0x73)),   # Alt+F4
    "minimize": ("Minimized window", (0x5B, 0x28)),         # Win+Down
    "minimize window": ("Minimized window", (0x5B, 0x28)),
    "maximize": ("Maximized window", (0x5B, 0x26)),         # Win+Up
    "maximize window": ("Maximized window", (0x5B, 0x26)),
    "show desktop": ("Showed desktop", (0x5B, 0x44)),       # Win+D
    "switch window": ("Switched window", (0x12, 0x09)),     # Alt+Tab
    "alt tab": ("Switched window", (0x12, 0x09)),
    "new tab": ("Opened new tab", (0x11, 0x54)),            # Ctrl+T
    "close tab": ("Closed tab", (0x11, 0x57)),              # Ctrl+W
    "reopen tab": ("Reopened tab", (0x11, 0x10, 0x54)),     # Ctrl+Shift+T
    "next tab": ("Next tab", (0x11, 0x09)),                 # Ctrl+Tab
    "previous tab": ("Previous tab", (0x11, 0x10, 0x09)),   # Ctrl+Shift+Tab
    "refresh": ("Refreshed", (0x74,)),                      # F5
    "reload": ("Refreshed", (0x74,)),
    "page down": ("Page Down", (0x22,)),
    "page up": ("Page Up", (0x21,)),
    "copy": ("Copied", (0x11, 0x43)),                       # Ctrl+C
    "paste": ("Pasted", (0x11, 0x56)),                      # Ctrl+V
    "undo": ("Undid", (0x11, 0x5A)),                        # Ctrl+Z
    "redo": ("Redid", (0x11, 0x59)),                        # Ctrl+Y
    "save": ("Saved", (0x11, 0x53)),                        # Ctrl+S
    "select all": ("Selected all", (0x11, 0x41)),           # Ctrl+A
}


def _normalize(text: str) -> str:
    cleaned = " ".join((text or "").strip().split())
    cleaned = _POLITE_PREFIX_RE.sub("", cleaned)
    cleaned = cleaned.rstrip("!?.,;:")
    prev = None
    while prev != cleaned:
        prev = cleaned
        cleaned = _TRAILING_FILLER_RE.sub("", cleaned).rstrip("!?.,;:").strip()
    return cleaned.strip()


def _clean_query(query: str) -> str:
    q = " ".join(query.strip().split()).strip("\"'")
    q = q.rstrip("!?.,;:")
    return q.strip()


def _is_safe_search_query(raw_text: str, query: str) -> bool:
    if not query or len(query) > 200:
        return False
    if _NON_FAST_QUERY_RE.search(raw_text):
        return False
    return True


def _validate_url_target(target: str) -> str | None:
    """Return a safe https/http URL if `target` is a valid web address, else None."""
    raw = target.strip()
    if not raw or any(ch.isspace() for ch in raw):
        return None
    if _WINDOWS_PATH_RE.match(raw) or _HOME_PATH_RE.match(raw):
        return None
    if raw.lower().startswith(("http://", "https://")):
        if len(raw) > MAX_LINK_CHARS or link_error(raw):
            return None
        return raw
    link = instant_link(raw)
    if not link or not link.startswith("https://") or link == raw:
        return None
    host = re.split(r"[/#?]", raw, maxsplit=1)[0].partition(":")[0]
    if host.count(".") == 1 and host.rpartition(".")[2].lower() in FILE_LIKE_TLDS:
        return None
    if len(link) > MAX_LINK_CHARS or link_error(link):
        return None
    return link


def _validate_folder_target(target: str) -> tuple[str, str] | None:
    """Return (resolved_path, label) for a known folder or existing local dir."""
    raw = target.strip().strip("\"'")
    if not raw:
        return None
    low = re.sub(r"\s+folder$", "", raw.casefold()).strip()
    if low in FOLDERS:
        folder_name = FOLDERS[low]
        path = str(Path.home() / folder_name)
        return path, folder_name
    if _WINDOWS_PATH_RE.match(raw) or _HOME_PATH_RE.match(raw):
        if link_error(raw):
            return None
        try:
            p = Path(raw).expanduser()
            if p.is_dir():
                return str(p), p.name or str(p)
        except OSError:
            return None
    return None


def _match_compound_search(text: str) -> dict[str, Any] | None:
    for pat in _YT_SEARCH_PATTERNS:
        m = pat.match(text)
        if m:
            q = _clean_query(m.group(1))
            if not _is_safe_search_query(text, q):
                return None
            # Reject "youtube folder" / "youtube app" type non-search? No, keep "youtube <q>"
            # except obvious standalone filler like "youtube please".
            if q.casefold() in {"please", "app", "website", "site", "home", "homepage"}:
                return None
            return {
                "kind": "search",
                "site": "youtube",
                "query": q,
                "url": f"https://www.youtube.com/results?search_query={quote_plus(q)}",
                "summary": f"Searching YouTube for {q!r}",
            }

    for pat in _GOOGLE_SEARCH_PATTERNS:
        m = pat.match(text)
        if m:
            q = _clean_query(m.group(1))
            if not _is_safe_search_query(text, q):
                return None
            if q.casefold() in {"please", "app", "website", "site", "home", "homepage"}:
                return None
            return {
                "kind": "search",
                "site": "google",
                "query": q,
                "url": f"https://www.google.com/search?q={quote_plus(q)}",
                "summary": f"Searching Google for {q!r}",
            }
    return None


def _match_single(text: str) -> dict[str, Any] | None:
    norm = _normalize(text)
    if not norm:
        return None
    low = norm.casefold()

    # 1. Headless Non-Display Background Manager commands (open/stop/count/status without display)
    bg_act = parse_non_display_command(norm)
    if bg_act is not None:
        return bg_act

    # 2. Compound verified multi-step workflows ("open notepad and type ...", "open brave and search youtube ...")
    comp_act = match_compound_plan(norm)
    if comp_act is not None:
        return comp_act

    # 3. Dedicated independent cursor commands (move, click, right-click, double-click, scroll)
    cursor_act = parse_cursor_command(norm)
    if cursor_act is not None:
        return cursor_act

    # 4. Media / system keys
    media = MEDIA_ACTIONS.get(low)
    if media is not None:
        action, vk, summary = media
        return {"kind": "media", "action": action, "vk": vk, "summary": summary}

    # 2. Compound YouTube / Google search
    search = _match_compound_search(norm)
    if search is not None:
        return search

    # 3. Direct URL / valid bare domain (no verb required)
    url = _validate_url_target(norm)
    if url is not None:
        return {"kind": "url", "url": url, "summary": f"Opened {url}"}

    # 4. Direct existing directory path (no verb required)
    if _WINDOWS_PATH_RE.match(norm.strip("\"'")) or _HOME_PATH_RE.match(norm.strip("\"'")):
        folder = _validate_folder_target(norm)
        if folder is not None:
            path, label = folder
            return {"kind": "folder", "path": path, "name": label, "summary": f"Opened folder {label}"}
        return None

    # 5. Verb-prefixed targets: "open <target>", "launch <target>", "go to <target>", ...
    m = _OPEN_VERB_RE.match(norm)
    if not m:
        return None
    target = m.group(1).strip().strip("\"'")
    if not target:
        return None
    t_low = target.casefold()
    # Strip trailing "app", "website", "site", "page" only if the core matches a known entry.
    t_core = re.sub(r"\s+(?:app|website|site|page)$", "", t_low).strip()

    # 5a. Explicit URL or domain after verb
    url = _validate_url_target(target)
    if url is not None:
        return {"kind": "url", "url": url, "summary": f"Opened {url}"}

    # 5b. Known user folder or existing local directory path
    folder = _validate_folder_target(target)
    if folder is not None:
        path, label = folder
        return {"kind": "folder", "path": path, "name": label, "summary": f"Opened folder {label}"}

    # 5c. Local Windows app (prefer Spotify desktop app when installed, fallback to web URL)
    app_key = t_low if t_low in APPS else (t_core if t_core in APPS else "")
    if app_key:
        spec = APPS[app_key]
        action: dict[str, Any] = {
            "kind": "app",
            "app": app_key,
            "summary": f"Opened {spec['label']}",
        }
        if "fallback_url" in spec:
            action["fallback_url"] = spec["fallback_url"]
        return action

    # 5d. Named site
    site_key = t_low if t_low in SITES else (t_core if t_core in SITES else "")
    if site_key:
        return {
            "kind": "url",
            "site": site_key,
            "url": SITES[site_key],
            "summary": f"Opened {SITE_LABELS.get(site_key, site_key)}",
        }

    return None


def _match_close_or_hotkey(text: str) -> dict[str, Any] | None:
    low = text.casefold().strip()
    if low in _INSTANT_HOTKEYS:
        label, vks = _INSTANT_HOTKEYS[low]
        return {"kind": "hotkey", "vks": vks, "summary": label}
    m = _CLOSE_RE.match(text)
    if m:
        target = " ".join(m.group(1).strip().casefold().split())
        if target in _CLOSE_APPS:
            return {
                "kind": "close_app",
                "app": target,
                "exes": _CLOSE_APPS[target],
                "summary": f"Closed {target.title()}",
            }
    return None


def match_fast_action(text: str) -> dict[str, Any] | None:
    """Pure parser returning a structured action dict, or None if the LLM should handle it."""
    if not isinstance(text, str):
        return None
    norm = _normalize(text)
    if not norm or len(norm) > 300:
        return None

    # Check instant hotkeys / close-app first ("Close the all PowerShell now.")
    quick = _match_close_or_hotkey(norm)
    if quick is not None:
        return quick

    # Check compound search / direct single action FIRST so
    # "open youtube and search lofi" stays one search action.
    single = _match_single(norm)
    if single is not None:
        return single

    # Safe chained instant actions: "open youtube and open notepad", "open chrome; open calc"
    parts = [p.strip() for p in _CHAIN_SPLIT_RE.split(norm) if p.strip()]
    if 2 <= len(parts) <= MAX_CHAIN_STEPS:
        actions: list[dict[str, Any]] = []
        for part in parts:
            sub = _match_close_or_hotkey(part) or _match_single(part)
            if sub is None:
                return None
            actions.append(sub)
        return {
            "kind": "chain",
            "actions": actions,
            "summary": "; ".join(a["summary"] for a in actions),
        }

    return None


def _send_media_key(vk: int) -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "Media keys are only supported on Windows"
    try:
        INPUT_KEYBOARD = 1
        KEYEVENTF_EXTENDEDKEY = 0x0001
        KEYEVENTF_KEYUP = 0x0002
        ULONG_PTR = ctypes.c_size_t

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", ctypes.c_ushort),
                ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ULONG_PTR),
            ]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [
                ("dx", ctypes.c_long),
                ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ULONG_PTR),
            ]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [
                ("uMsg", ctypes.c_ulong),
                ("wParamL", ctypes.c_ushort),
                ("wParamH", ctypes.c_ushort),
            ]

        class _INPUTUNION(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

        class INPUT(ctypes.Structure):
            _anonymous_ = ("u",)
            _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int]
        user32.SendInput.restype = ctypes.c_uint

        arr = (INPUT * 2)()
        arr[0].type = INPUT_KEYBOARD
        arr[0].ki = KEYBDINPUT(vk, 0, KEYEVENTF_EXTENDEDKEY, 0, OUR_TAG)
        arr[1].type = INPUT_KEYBOARD
        arr[1].ki = KEYBDINPUT(vk, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0, OUR_TAG)
        sent = user32.SendInput(2, arr, ctypes.sizeof(INPUT))
        if sent == 2:
            return True, f"Sent VK 0x{vk:02X}"

        # Fallback to keybd_event if SendInput reports partial delivery.
        user32.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_ulong, ULONG_PTR]
        user32.keybd_event.restype = None
        user32.keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY, OUR_TAG)
        user32.keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, OUR_TAG)
        return True, f"Sent VK 0x{vk:02X} via keybd_event"
    except Exception as exc:
        return False, str(exc)


def _find_app_executable(spec: dict[str, Any]) -> str | None:
    exe = spec.get("exe")
    if exe:
        found = shutil.which(exe)
        if found:
            return found
    for raw in spec.get("candidates", ()):
        expanded = os.path.expandvars(raw)
        if Path(expanded).is_file():
            return expanded
    fallback_exe = spec.get("fallback_exe")
    if fallback_exe:
        found = shutil.which(fallback_exe)
        if found:
            return found
    return None


def _launch_app(app_key: str) -> tuple[bool, str]:
    spec = APPS.get(app_key)
    if not spec:
        return False, f"Unknown app: {app_key}"
    uri = spec.get("uri")
    exe_path = _find_app_executable(spec)

    if exe_path:
        try:
            flags = CREATE_NEW_CONSOLE if spec.get("console") else 0
            # .cmd/.bat launchers (e.g. code.cmd) run cleanly via startfile on Windows.
            if sys.platform == "win32" and exe_path.lower().endswith((".cmd", ".bat")) and not spec.get("console"):
                os.startfile(exe_path)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(
                    [exe_path],
                    creationflags=flags if sys.platform == "win32" else 0,
                    close_fds=True,
                )
            return True, exe_path
        except Exception as exc:
            if not uri and not spec.get("fallback_url"):
                return False, str(exc)

    if uri and sys.platform == "win32":
        try:
            os.startfile(uri)  # type: ignore[attr-defined]
            return True, uri
        except Exception:
            pass

    fallback_url = spec.get("fallback_url")
    if fallback_url:
        try:
            ok = bool(webbrowser.open(fallback_url))
            return ok, fallback_url
        except Exception as exc:
            return False, str(exc)

    return False, f"Could not find {spec['label']}"


def _open_folder(path: str) -> tuple[bool, str]:
    if link_error(path):
        return False, "Refused unsafe path"
    try:
        target = Path(path).expanduser()
        if not target.is_dir():
            return False, f"Folder does not exist: {target}"
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(target)], close_fds=True)
        return True, str(target)
    except Exception as exc:
        return False, str(exc)


def _send_hotkey_combo(vks: tuple[int, ...]) -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "Hotkeys are only supported on Windows"
    try:
        own_hwnds = tuple(_OWN_HWNDS_FN()) if _OWN_HWNDS_FN else ()
        target_hwnd = _TARGET_HWND_FN() if _TARGET_HWND_FN else None
        if target_hwnd:
            from ..act.win_window_ops import smart_focus_window

            smart_focus_window(target_hwnd, exclude_hwnds=own_hwnds, wait_s=0.3)

        user32 = ctypes.windll.user32
        KEYEVENTF_KEYUP = 0x0002
        for vk in vks:
            user32.keybd_event(vk, 0, 0, OUR_TAG)
        for vk in reversed(vks):
            user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, OUR_TAG)
        return True, "+".join(hex(v) for v in vks)
    except Exception as exc:
        return False, str(exc)


def _close_windows_app(exes: tuple[str, ...], *, silent: bool = True) -> tuple[bool, str]:
    """Targeted Silent End Task via BG Manager (protects SkyBlitz & OS, zero window focus steal)."""
    if sys.platform != "win32":
        return False, "Closing apps is only supported on Windows"
    mgr = get_non_display_manager()
    total_stopped = 0
    total_found = 0
    pids_seen: list[int] = []
    for exe in exes:
        res = mgr.silent_end_task(exe) if silent else mgr.stop_app(exe, force=True)
        if res.protected:
            return False, res.summary
        total_found += res.found_count
        total_stopped += res.stopped_count
        pids_seen.extend(res.pids)
    if total_stopped > 0:
        pid_note = f" (PIDs: {', '.join(str(p) for p in pids_seen[:5])})" if pids_seen else ""
        return True, f"Silently ended {total_stopped}/{total_found} instance(s){pid_note}"
    if total_found == 0:
        return False, "No matching running window or background process found"
    return False, f"Failed to stop running process ({total_found} remaining)"


def _execute_single(action: dict[str, Any]) -> tuple[bool, str]:
    kind = action.get("kind")
    if kind in {"url", "search"}:
        url = str(action.get("url", ""))
        if not url or link_error(url):
            return False, f"Invalid URL: {url}"
        try:
            ok = bool(webbrowser.open(url))
            return ok, url
        except Exception as exc:
            return False, str(exc)
    if kind == "app":
        return _launch_app(str(action.get("app", "")))
    if kind == "folder":
        return _open_folder(str(action.get("path", "")))
    if kind == "media":
        return _send_media_key(int(action["vk"]))
    if kind == "compound":
        own_hwnds = tuple(_OWN_HWNDS_FN()) if _OWN_HWNDS_FN else ()
        target_hwnd = _TARGET_HWND_FN() if _TARGET_HWND_FN else None
        return execute_compound_plan(action, own_hwnds=own_hwnds, saved_target_hwnd=target_hwnd)
    if kind == "non_display":
        res = execute_non_display_action(action)
        return res.ok, f"{res.summary}" + (f" ({res.detail})" if res.detail else "")
    if kind == "cursor":
        res = execute_cursor_action(action)
        return res.ok, res.detail or res.summary
    if kind == "hotkey":
        return _send_hotkey_combo(tuple(int(v) for v in action["vks"]))
    if kind == "close_app":
        return _close_windows_app(tuple(str(e) for e in action["exes"]))
    return False, f"Unsupported fast action kind: {kind}"


def execute_fast_action(text: str) -> FastActionResult:
    """Match and execute a fast local action immediately (zero LLM round-trip)."""
    t0 = time.perf_counter()
    action = match_fast_action(text)
    if action is None:
        return FastActionResult(
            matched=False,
            ok=False,
            summary="",
            detail="",
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            kind="none",
        )

    if action.get("kind") == "chain":
        details: list[str] = []
        all_ok = True
        for sub in action["actions"]:
            ok, detail = _execute_single(sub)
            details.append(detail)
            if not ok:
                all_ok = False
        return FastActionResult(
            matched=True,
            ok=all_ok,
            summary=str(action["summary"]),
            detail="; ".join(d for d in details if d),
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            kind="chain",
        )

    ok, detail = _execute_single(action)
    return FastActionResult(
        matched=True,
        ok=ok,
        summary=str(action["summary"]),
        detail=detail,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        kind=str(action.get("kind", "instant")),
    )
