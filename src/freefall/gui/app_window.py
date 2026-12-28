"""SkyBlitz Windows Desktop GUI built on stdlib ``tkinter`` / ``ttk`` + Win32 ``ctypes``.

Zero external GUI dependencies. Mirrors macOS ``Theme.swift`` aesthetics and
talks to the local ``freefall serve`` brain over ``/v1/session``.
"""

from __future__ import annotations

import collections
import concurrent.futures
import os
import queue
import sys
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from tkinter import messagebox, ttk
from typing import Any, Callable
from urllib.parse import urlsplit

from ..redact import redact
from .brain_process import BrainProcess
from .storage import (
    VALID_MODES,
    GuiSettings,
    HistoryEntry,
    KeyStorageError,
    KeyStore,
    append_history,
    build_provider_spec,
    clear_history,
    get_provider_info,
    gui_data_dir,
    load_history,
    load_provider_catalog,
    load_settings,
    save_settings,
    test_provider_connection,
    warm_provider_origin,
)
from .theme import (
    Fonts,
    Palette,
    apply_ttk_theme,
    buddy_state_from_label,
    buddy_style,
    enable_dpi_awareness,
    get_foreground_hwnd,
    restore_foreground_hwnd,
    set_exclude_from_capture,
    set_window_dark_titlebar,
)
from .ws_client import (
    FreefallWSClient,
    GuiEvent,
    OptionalMicCapture,
    OptionalScreenCapture,
    probe_dependencies,
)

# Try to reuse an external freefall.overlay module if one exists.
try:  # pragma: no cover - optional repo extension
    from .. import overlay as _external_overlay  # type: ignore[attr-defined]
except Exception:
    _external_overlay = None

# Optional zero-latency local command fast-path (loaded lazily so GUI works standalone).
def _load_fast_actions() -> Any:
    try:
        from . import fast_actions as _fa  # type: ignore[import-not-found]

        return _fa
    except ImportError:
        return None
    except Exception:
        return None


def _match_fast_action(text: str) -> bool:
    fa = _load_fast_actions()
    if fa is None:
        return False
    matcher = getattr(fa, "match_fast_action", None)
    if not callable(matcher):
        return False
    try:
        return bool(matcher(text))
    except Exception:
        return False


def _run_fast_action(text: str) -> dict[str, Any]:
    t0 = time.perf_counter()
    fa = _load_fast_actions()
    if fa is None or not callable(getattr(fa, "execute_fast_action", None)):
        return {
            "matched": False,
            "ok": False,
            "summary": "Fast actions module unavailable",
            "detail": "",
            "elapsed_ms": (time.perf_counter() - t0) * 1000.0,
        }
    try:
        res = fa.execute_fast_action(text)
        elapsed = getattr(res, "elapsed_ms", None)
        if not isinstance(elapsed, (int, float)):
            elapsed = (time.perf_counter() - t0) * 1000.0
        return {
            "matched": bool(getattr(res, "matched", False)),
            "ok": bool(getattr(res, "ok", False)),
            "summary": str(getattr(res, "summary", "") or ""),
            "detail": str(getattr(res, "detail", "") or ""),
            "elapsed_ms": float(elapsed),
        }
    except Exception as exc:
        return {
            "matched": True,
            "ok": False,
            "summary": redact(f"{type(exc).__name__}: {exc}"),
            "detail": "",
            "elapsed_ms": (time.perf_counter() - t0) * 1000.0,
        }


@dataclass
class _TaskItem:
    task_id: str
    text: str
    mode: str
    kind: str  # "instant" | "llm"
    status: str  # "Instant" | "Queued" | "Running" | "Done" | "Error" | "Cancelled"
    created_ts: float
    started_ts: float | None = None
    ended_ts: float | None = None
    elapsed_ms: float | None = None
    summary: str = ""
    detail: str = ""
    future: "concurrent.futures.Future[Any] | None" = None


# Status chip -> (fg_hex, bg_hex)
_TASK_CHIP_COLORS: dict[str, tuple[str, str]] = {
    "Instant": (Palette.SKY, Palette.SKY_SOFT),
    "Queued": (Palette.HOLD, Palette.HOLD_SOFT),
    "Running": (Palette.CANOPY_HI, Palette.CANOPY_SOFT),
    "Done": (Palette.LANDED, Palette.LANDED_SOFT),
    "Error": (Palette.CUTAWAY, Palette.CUTAWAY_SOFT),
    "Cancelled": (Palette.INK3, Palette.SURFACE_ELEV),
}


def _format_elapsed(ms: float) -> str:
    if ms < 1000.0:
        return f"{ms:.0f} ms"
    return f"{ms / 1000.0:.1f}s"


PLACEHOLDER_TEXT = "Ask SkyBlitz to do something..."
MODE_LABELS = (
    ("dry-run", "Dry-run"),
    ("background", "Background"),
    ("drive", "Drive"),
    ("guide", "Guide"),
)


# --------------------------------------------------------------- Global hotkey

class GlobalHotkey:
    """Safe Win32 ``RegisterHotKey`` listener thread (defaults to Alt+Space)."""

    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012
    MOD_ALT = 0x0001
    MOD_CONTROL = 0x0002
    MOD_SHIFT = 0x0004
    MOD_NOREPEAT = 0x4000
    VK_SPACE = 0x20
    HOTKEY_ID = 0x4646

    def __init__(self, on_trigger: Callable[[], None], combo: str = "Alt+Space") -> None:
        self._on_trigger = on_trigger
        self._combo = combo
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._stop = threading.Event()
        self.active_combo: str | None = None

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        if self._thread and self._thread.is_alive():
            return True
        self._stop.clear()
        ready = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(ready,), name="freefall-hotkey", daemon=True)
        self._thread.start()
        ready.wait(timeout=1.0)
        return self.active_combo is not None

    def stop(self) -> None:
        self._stop.set()
        if sys.platform == "win32" and self._thread_id is not None:
            try:
                import ctypes

                ctypes.windll.user32.PostThreadMessageW(int(self._thread_id), self.WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None
        self._thread_id = None
        self.active_combo = None

    def _run(self, ready: threading.Event) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = int(kernel32.GetCurrentThreadId())

        # Try preferred combo first, then fallback combos.
        candidates = [
            ("Alt+Space", self.MOD_ALT | self.MOD_NOREPEAT, self.VK_SPACE),
            ("Ctrl+Shift+Space", self.MOD_CONTROL | self.MOD_SHIFT | self.MOD_NOREPEAT, self.VK_SPACE),
        ]
        if self._combo.lower().startswith("ctrl"):
            candidates.reverse()

        registered = False
        for label, mods, vk in candidates:
            if user32.RegisterHotKey(None, self.HOTKEY_ID, mods, vk):
                self.active_combo = label
                registered = True
                break
        ready.set()
        if not registered:
            return

        msg = wintypes.MSG()
        try:
            while not self._stop.is_set():
                res = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if res <= 0:
                    break
                if msg.message == self.WM_HOTKEY and msg.wParam == self.HOTKEY_ID:
                    try:
                        self._on_trigger()
                    except Exception:
                        pass
        finally:
            try:
                user32.UnregisterHotKey(None, self.HOTKEY_ID)
            except Exception:
                pass
            self.active_combo = None


# --------------------------------------------------------------- Floating overlay

class FloatingOverlay:
    """Compact always-on-top SkyBlitz Drop pill with inline confirmation banner."""

    def __init__(
        self,
        master: tk.Tk,
        fonts: Fonts,
        *,
        on_click_open: Callable[[], None],
        on_confirm: Callable[[bool], None],
        exclude_from_capture: bool = True,
    ) -> None:
        self._master = master
        self._fonts = fonts
        self._on_click_open = on_click_open
        self._on_confirm = on_confirm
        self._exclude = exclude_from_capture
        self._visible = False
        self._drag_origin: tuple[int, int] | None = None
        self._state = "idle"
        self._confirm_active = False

        self.win = tk.Toplevel(master)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        try:
            self.win.attributes("-alpha", 0.94)
        except tk.TclError:
            pass
        self.win.configure(bg=Palette.OVERLAY_BORDER)

        self._inner = tk.Frame(self.win, bg=Palette.OVERLAY_BG, padx=10, pady=6)
        self._inner.pack(fill="both", expand=True, padx=1, pady=1)

        # Top pill row
        self._row = tk.Frame(self._inner, bg=Palette.OVERLAY_BG)
        self._row.pack(fill="x")

        self._dot = tk.Canvas(self._row, width=16, height=16, bg=Palette.OVERLAY_BG, highlightthickness=0)
        self._dot.pack(side="left", padx=(0, 7))
        self._dot_id = self._dot.create_oval(3, 3, 13, 13, fill=Palette.LANDED, outline="")

        self._status_lbl = tk.Label(
            self._row,
            text="SkyBlitz · Ready",
            bg=Palette.OVERLAY_BG,
            fg=Palette.INK,
            font=fonts.small_bold,
        )
        self._status_lbl.pack(side="left")

        self._detail_lbl = tk.Label(
            self._row,
            text="",
            bg=Palette.OVERLAY_BG,
            fg=Palette.INK2,
            font=fonts.caption,
        )
        self._detail_lbl.pack(side="left", padx=(6, 0))

        # Inline confirm frame (hidden unless confirm.request/drive.request active)
        self._confirm_frame = tk.Frame(self._inner, bg=Palette.OVERLAY_BG, pady=6)
        self._confirm_text = tk.Label(
            self._confirm_frame,
            text="",
            bg=Palette.OVERLAY_BG,
            fg=Palette.INK,
            font=fonts.small,
            wraplength=280,
            justify="left",
        )
        self._confirm_text.pack(fill="x", anchor="w")
        btn_row = tk.Frame(self._confirm_frame, bg=Palette.OVERLAY_BG)
        btn_row.pack(fill="x", pady=(6, 0))
        ttk.Button(btn_row, text="Approve", style="Landed.TButton", command=lambda: self._on_confirm(True)).pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(btn_row, text="Cancel", style="Slate.TButton", command=lambda: self._on_confirm(False)).pack(
            side="left"
        )

        # Drag + click bindings
        for w in (self._inner, self._row, self._dot, self._status_lbl, self._detail_lbl):
            w.bind("<ButtonPress-1>", self._start_drag)
            w.bind("<B1-Motion>", self._do_drag)
            w.bind("<Double-Button-1>", lambda _e: self._on_click_open())

        self._place_default()

    def _place_default(self) -> None:
        self.win.update_idletasks()
        sw = self.win.winfo_screenwidth()
        x = max(16, sw - 260)
        y = 24
        self.win.geometry(f"+{x}+{y}")

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_origin = (event.x_root - self.win.winfo_x(), event.y_root - self.win.winfo_y())

    def _do_drag(self, event: tk.Event) -> None:
        if self._drag_origin is None:
            return
        nx = event.x_root - self._drag_origin[0]
        ny = event.y_root - self._drag_origin[1]
        self.win.geometry(f"+{nx}+{ny}")

    def set_visible(self, visible: bool) -> None:
        self._visible = bool(visible)
        if self._visible:
            self.win.deiconify()
            self.win.update_idletasks()
            set_exclude_from_capture(self.win, self._exclude)
        elif not self._confirm_active:
            self.win.withdraw()

    def set_exclude_from_capture(self, exclude: bool) -> None:
        self._exclude = bool(exclude)
        if self.win.winfo_viewable():
            set_exclude_from_capture(self.win, self._exclude)

    def set_status(self, state: str, text: str | None = None, detail: str = "") -> None:
        self._state = state
        accent, _bg, word = buddy_style(state)
        self._dot.itemconfigure(self._dot_id, fill=accent)
        self._status_lbl.configure(text=text or f"SkyBlitz · {word}")
        short_detail = (detail or "").strip()
        if len(short_detail) > 28:
            short_detail = short_detail[:27] + "…"
        self._detail_lbl.configure(text=short_detail)

    def show_confirm(self, summary: str) -> None:
        self._confirm_active = True
        self._confirm_text.configure(text=summary)
        self._confirm_frame.pack(fill="x", anchor="w")
        self.win.deiconify()
        self.win.lift()
        self.win.update_idletasks()
        set_exclude_from_capture(self.win, self._exclude)

    def hide_confirm(self) -> None:
        self._confirm_active = False
        self._confirm_frame.pack_forget()
        if not self._visible:
            self.win.withdraw()

    def set_caption(self, text: str, kind: str = "say") -> None:
        del kind
        cleaned = (text or "").strip()
        if cleaned:
            short = cleaned[:36] + ("…" if len(cleaned) > 36 else "")
            self._detail_lbl.configure(text=short)

    def add_draw(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs

    def add_ripple(self, x: float, y: float, color: str | None = None) -> None:
        del x, y, color

    def set_target(self, x: float, y: float, label: str = "") -> None:
        del x, y, label

    def clear_draws(self) -> None:
        pass

    def destroy(self) -> None:
        try:
            self.win.destroy()
        except tk.TclError:
            pass


class _WindowsOverlayAdapter:
    """Adapts ``freefall.overlay.WindowsOverlay`` to the GUI's overlay interface."""

    def __init__(
        self,
        root: tk.Misc,
        *,
        on_stop: Callable[[], None],
        on_confirm: Callable[[bool], None],
        exclude_from_capture: bool = True,
    ) -> None:
        state = _external_overlay.OverlayState()
        state.set_capture_excluded(exclude_from_capture)
        self._overlay = _external_overlay.WindowsOverlay(root, state=state, on_stop=on_stop)
        self._state = state
        self._on_confirm = on_confirm
        self._visible = False
        self._confirm_active = False
        self._confirm_seq = 0

    def set_visible(self, visible: bool) -> None:
        self._visible = bool(visible)
        self._state.set_visible(self._visible or self._confirm_active)

    def set_exclude_from_capture(self, exclude: bool) -> None:
        self._state.set_capture_excluded(bool(exclude))

    def set_status(self, state: str, text: str | None = None, detail: str = "") -> None:
        label = (detail or text or "").strip()
        if label.startswith("SkyBlitz · "):
            label = label[len("SkyBlitz · ") :]
        elif label.startswith("Freefall · "):
            label = label[len("Freefall · ") :]
        mapping = {
            "ready": "idle",
            "offline": "idle",
            "connecting": "thinking",
            "listening": "listening",
            "thinking": "thinking",
            "working": "working",
            "waiting": "waiting",
            "paused": "paused",
            "error": "error",
            "done": "done",
        }
        self._state.set_status(mapping.get(state, "idle"), label)

    def show_confirm(self, summary: str) -> None:
        self._confirm_active = True
        self._confirm_seq += 1
        cid = f"gui-{self._confirm_seq}"
        self._state.show_confirm(
            confirm_id=cid,
            summary=summary,
            timeout=60.0,
            on_confirm=lambda: self._on_confirm(True),
            on_cancel=lambda: self._on_confirm(False),
        )
        self._state.set_visible(True)

    def hide_confirm(self) -> None:
        self._confirm_active = False
        self._state.clear_confirm()
        if not self._visible:
            self._state.set_visible(False)

    def set_caption(self, text: str, kind: str = "say") -> None:
        if hasattr(self._state, "set_caption"):
            self._state.set_caption(text, kind=kind)

    def add_draw(self, *args: Any, **kwargs: Any) -> None:
        if kwargs.get("kind") == "clear":
            self.clear_draws()
            return
        if not hasattr(self._state, "add_draw") or not hasattr(_external_overlay, "DrawItem"):
            return
        item = _external_overlay.DrawItem(*args, **kwargs)
        self._state.add_draw(item)

    def add_ripple(self, x: float, y: float, color: str | None = None) -> None:
        if hasattr(self._state, "add_ripple"):
            self._state.add_ripple(float(x), float(y), color=color)

    def set_target(self, x: float, y: float, label: str = "") -> None:
        if hasattr(self._state, "set_target"):
            self._state.set_target(float(x), float(y), label=label)

    def clear_draws(self) -> None:
        if hasattr(self._state, "clear_draws"):
            self._state.clear_draws()

    def destroy(self) -> None:
        self._overlay.close()


# --------------------------------------------------------------- Settings dialog

class SettingsDialog(tk.Toplevel):
    """Tabbed Settings dialog: Provider & Keys, Behavior & Overlay, Diagnostics."""

    def __init__(
        self,
        parent: tk.Tk,
        fonts: Fonts,
        settings: GuiSettings,
        key_store: KeyStore,
        brain: BrainProcess,
        on_save_and_restart: Callable[[GuiSettings], None],
        on_apply_behavior: Callable[[GuiSettings], None],
        initial_tab: int = 0,
    ) -> None:
        super().__init__(parent)
        self.title("SkyBlitz Settings")
        self.configure(bg=Palette.BG)
        self.geometry("660x540")
        self.minsize(580, 460)
        self.transient(parent)
        self.grab_set()

        self._fonts = fonts
        self._settings = settings.normalized()
        self._key_store = key_store
        self._brain = brain
        self._on_save_and_restart = on_save_and_restart
        self._on_apply_behavior = on_apply_behavior
        self._catalog = load_provider_catalog()
        self._log_after_id: str | None = None
        self._conn_test_queue: "queue.Queue[tuple[bool, str, float]]" = queue.Queue()
        self._conn_poll_after_id: str | None = None

        self.update_idletasks()
        set_window_dark_titlebar(self)

        # Footer packed first with side="bottom" so Save & Restart Brain is never clipped.
        footer = tk.Frame(self, bg=Palette.BG, padx=14, pady=10)
        footer.pack(side="bottom", fill="x")
        ttk.Button(footer, text="Close", style="Slate.TButton", command=self._on_close).pack(side="right")
        ttk.Button(
            footer,
            text="Save & Restart Brain",
            style="Canopy.TButton",
            command=self._save_and_restart,
        ).pack(side="right", padx=(0, 8))

        # Notebook container
        self._notebook = ttk.Notebook(self)
        self._notebook.pack(fill="both", expand=True, padx=14, pady=(12, 8))

        self._build_provider_tab()
        self._build_behavior_tab()
        self._build_diagnostics_tab()

        if 0 <= initial_tab < 3:
            self._notebook.select(initial_tab)

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._refresh_logs_loop()

    # ----------------------------------------------------------- Tab 1: Provider & Keys

    def _build_provider_tab(self) -> None:
        tab = tk.Frame(self._notebook, bg=Palette.SURFACE, padx=16, pady=14)
        self._notebook.add(tab, text="Provider & Keys")

        self._provider_names = [p.display_name for p in self._catalog]
        self._provider_by_name = {p.display_name: p for p in self._catalog}
        current_info = get_provider_info(self._settings.provider, self._catalog)

        tk.Label(tab, text="Model Provider", bg=Palette.SURFACE, fg=Palette.INK, font=self._fonts.small_bold).grid(
            row=0, column=0, sticky="w", pady=(0, 4)
        )
        self._provider_var = tk.StringVar(value=current_info.display_name)
        self._provider_combo = ttk.Combobox(
            tab, textvariable=self._provider_var, values=self._provider_names, state="readonly", width=36
        )
        self._provider_combo.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        self._provider_combo.bind("<<ComboboxSelected>>", self._on_provider_changed)

        self._provider_desc = tk.Label(
            tab, text=current_info.description, bg=Palette.SURFACE, fg=Palette.INK2, font=self._fonts.caption
        )
        self._provider_desc.grid(row=1, column=2, sticky="w", padx=(10, 0), pady=(0, 10))

        # Model
        tk.Label(tab, text="Model", bg=Palette.SURFACE, fg=Palette.INK, font=self._fonts.small_bold).grid(
            row=2, column=0, sticky="w", pady=(0, 4)
        )
        self._model_var = tk.StringVar(value=self._settings.model or current_info.default_model)
        self._model_combo = ttk.Combobox(
            tab, textvariable=self._model_var, values=list(current_info.suggested_models), width=36
        )
        self._model_combo.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 10))

        # Base URL (for every network provider / third-party / local server)
        url_hdr = tk.Frame(tab, bg=Palette.SURFACE)
        url_hdr.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(0, 4))
        tk.Label(
            url_hdr,
            text="Base URL (optional override for any provider)",
            bg=Palette.SURFACE,
            fg=Palette.INK,
            font=self._fonts.small_bold,
        ).pack(side="left")
        self._default_url_hint = tk.Label(
            url_hdr,
            text="",
            bg=Palette.SURFACE,
            fg=Palette.INK3,
            font=self._fonts.caption,
        )
        self._default_url_hint.pack(side="right")

        self._base_url_var = tk.StringVar(
            value=self._settings.base_url or (current_info.default_base_url or "")
        )
        self._base_url_entry = ttk.Entry(tab, textvariable=self._base_url_var)
        self._base_url_entry.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(0, 10))

        conn_bar = tk.Frame(tab, bg=Palette.SURFACE)
        conn_bar.grid(row=5, column=2, sticky="ew", padx=(8, 0), pady=(0, 10))
        self._test_conn_btn = ttk.Button(
            conn_bar,
            text="Test Connection",
            style="Slate.TButton",
            command=self._run_connection_test,
        )
        self._test_conn_btn.pack(side="left")
        self._conn_test_lbl = tk.Label(
            tab,
            text="",
            bg=Palette.SURFACE,
            fg=Palette.INK2,
            font=self._fonts.caption,
            anchor="w",
        )
        self._conn_test_lbl.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(0, 8))

        # API Key (DPAPI-encrypted)
        key_header = tk.Frame(tab, bg=Palette.SURFACE)
        key_header.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(0, 4))
        self._key_title = tk.Label(
            key_header, text="API Key", bg=Palette.SURFACE, fg=Palette.INK, font=self._fonts.small_bold
        )
        self._key_title.pack(side="left")
        self._key_status_lbl = tk.Label(
            key_header, text="", bg=Palette.SURFACE, fg=Palette.LANDED, font=self._fonts.caption
        )
        self._key_status_lbl.pack(side="right")

        self._key_var = tk.StringVar(value="")
        self._show_key = False
        self._key_entry = ttk.Entry(tab, textvariable=self._key_var, show="•")
        self._key_entry.grid(row=8, column=0, columnspan=2, sticky="ew", pady=(0, 4))

        key_btns = tk.Frame(tab, bg=Palette.SURFACE)
        key_btns.grid(row=8, column=2, sticky="w", padx=(8, 0), pady=(0, 4))
        self._toggle_key_btn = ttk.Button(key_btns, text="Show", style="Slate.TButton", command=self._toggle_show_key)
        self._toggle_key_btn.pack(side="left", padx=(0, 6))
        ttk.Button(key_btns, text="Delete", style="Slate.TButton", command=self._delete_key).pack(side="left")

        dpapi_note = (
            "Keys are encrypted with Windows DPAPI (CryptProtectData) to your Windows account "
            f"in {self._key_store.path.name} and injected only into the local brain process."
            if self._key_store.supported
            else "DPAPI is unavailable on this OS — API keys will not be written to disk."
        )
        tk.Label(
            tab,
            text=dpapi_note,
            bg=Palette.SURFACE,
            fg=Palette.INK3,
            font=self._fonts.caption,
            wraplength=580,
            justify="left",
        ).grid(row=9, column=0, columnspan=3, sticky="w", pady=(4, 12))

        # Speech / STT
        tk.Label(tab, text="Voice / STT", bg=Palette.SURFACE, fg=Palette.INK, font=self._fonts.small_bold).grid(
            row=10, column=0, sticky="w", pady=(0, 4)
        )
        self._stt_var = tk.StringVar(value=self._settings.stt_provider)
        stt_choices = ["off", "openai", "deepgram", "whisper-local"]
        ttk.Combobox(tab, textvariable=self._stt_var, values=stt_choices, width=20).grid(
            row=11, column=0, sticky="w"
        )
        self._stt_lang_var = tk.StringVar(value=self._settings.stt_language)
        ttk.Entry(tab, textvariable=self._stt_lang_var, width=12).grid(row=11, column=1, sticky="w", padx=(8, 0))
        tk.Label(
            tab, text="language (e.g. auto, en)", bg=Palette.SURFACE, fg=Palette.INK3, font=self._fonts.caption
        ).grid(row=11, column=2, sticky="w", padx=(8, 0))

        # Host / Port
        net_frame = tk.Frame(tab, bg=Palette.SURFACE)
        net_frame.grid(row=12, column=0, columnspan=3, sticky="ew", pady=(14, 0))
        tk.Label(net_frame, text="Brain Host:", bg=Palette.SURFACE, fg=Palette.INK2, font=self._fonts.small).pack(
            side="left"
        )
        self._host_var = tk.StringVar(value=self._settings.host)
        ttk.Entry(net_frame, textvariable=self._host_var, width=16).pack(side="left", padx=(6, 14))
        tk.Label(net_frame, text="Port:", bg=Palette.SURFACE, fg=Palette.INK2, font=self._fonts.small).pack(
            side="left"
        )
        self._port_var = tk.StringVar(value=str(self._settings.port))
        ttk.Entry(net_frame, textvariable=self._port_var, width=8).pack(side="left", padx=(6, 0))

        tab.columnconfigure(0, weight=1)
        tab.columnconfigure(1, weight=1)
        self._sync_provider_ui(current_info)

    def _on_provider_changed(self, _event: Any = None) -> None:
        info = self._provider_by_name.get(self._provider_var.get()) or self._catalog[0]
        self._model_combo.configure(values=list(info.suggested_models))
        self._model_var.set(info.default_model)
        self._base_url_var.set(info.default_base_url or "")
        self._key_var.set("")
        self._conn_test_lbl.configure(text="", fg=Palette.INK2)
        self._sync_provider_ui(info)

    def _sync_provider_ui(self, info: Any) -> None:
        self._provider_desc.configure(text=info.description)
        if info.vendor != "fake":
            self._base_url_entry.configure(state="normal")
            self._default_url_hint.configure(
                text=f"default: {info.default_base_url}" if info.default_base_url else ""
            )
        else:
            self._base_url_entry.configure(state="disabled")
            self._default_url_hint.configure(text="offline")
        if not info.key_env:
            self._key_title.configure(text="API Key (not required)")
            self._key_status_lbl.configure(text="No key needed", fg=Palette.INK3)
            self._key_entry.configure(state="disabled")
        else:
            self._key_title.configure(text=f"API Key ({info.key_env})")
            self._key_entry.configure(state="normal")
            if self._key_store.has_key(info.key_env):
                self._key_status_lbl.configure(text="Saved (DPAPI encrypted)", fg=Palette.LANDED)
            elif info.needs_key:
                self._key_status_lbl.configure(text="Not set", fg=Palette.HOLD)
            else:
                self._key_status_lbl.configure(text="Optional", fg=Palette.INK3)

    def _poll_conn_test(self) -> None:
        self._conn_poll_after_id = None
        if not self.winfo_exists():
            return
        try:
            ok, msg, ms = self._conn_test_queue.get_nowait()
        except queue.Empty:
            self._conn_poll_after_id = self.after(50, self._poll_conn_test)
            return
        self._test_conn_btn.configure(state="normal")
        if ok:
            detail = msg.removeprefix("OK").strip(" —·:-()")
            text = f"OK · {ms:.0f} ms" + (f" · {detail}" if detail else "")
            self._conn_test_lbl.configure(text=text, fg=Palette.LANDED)
        else:
            suffix = f" ({ms:.0f} ms)" if ms > 0 else ""
            self._conn_test_lbl.configure(text=f"{msg}{suffix}", fg=Palette.CUTAWAY)

    def _run_connection_test(self) -> None:
        info = self._provider_by_name.get(self._provider_var.get()) or self._catalog[0]
        model = self._model_var.get().strip() or info.default_model
        base_url = self._base_url_var.get().strip()
        api_key = self._key_var.get().strip()
        if not api_key and info.key_env:
            api_key = self._key_store.get_key(info.key_env) or ""

        # Drain any stale result before starting a fresh test.
        while True:
            try:
                self._conn_test_queue.get_nowait()
            except queue.Empty:
                break

        self._test_conn_btn.configure(state="disabled")
        self._conn_test_lbl.configure(text=f"Testing {info.display_name}…", fg=Palette.SKY)

        q = self._conn_test_queue

        def _worker() -> None:
            result = test_provider_connection(
                info.id,
                model=model,
                base_url=base_url,
                api_key=api_key or None,
                timeout=6.0,
            )
            q.put(result)

        threading.Thread(target=_worker, name="freefall-conn-test", daemon=True).start()
        if self._conn_poll_after_id is None:
            self._conn_poll_after_id = self.after(50, self._poll_conn_test)

    def _toggle_show_key(self) -> None:
        self._show_key = not self._show_key
        self._key_entry.configure(show="" if self._show_key else "•")
        self._toggle_key_btn.configure(text="Hide" if self._show_key else "Show")

    def _delete_key(self) -> None:
        info = self._provider_by_name.get(self._provider_var.get())
        if not info or not info.key_env:
            return
        self._key_store.delete_key(info.key_env)
        self._key_var.set("")
        self._sync_provider_ui(info)

    # ----------------------------------------------------------- Tab 2: Behavior & Overlay

    def _build_behavior_tab(self) -> None:
        tab = tk.Frame(self._notebook, bg=Palette.SURFACE, padx=16, pady=16)
        self._notebook.add(tab, text="Behavior & Overlay")

        tk.Label(tab, text="Default Mode", bg=Palette.SURFACE, fg=Palette.INK, font=self._fonts.small_bold).pack(
            anchor="w", pady=(0, 4)
        )
        self._mode_var = tk.StringVar(value=self._settings.mode)
        ttk.Combobox(tab, textvariable=self._mode_var, values=list(VALID_MODES), state="readonly", width=22).pack(
            anchor="w", pady=(0, 14)
        )

        self._live_var = tk.BooleanVar(value=self._settings.live_enabled)
        self._overlay_var = tk.BooleanVar(value=self._settings.overlay_enabled)
        self._exclude_cap_var = tk.BooleanVar(value=self._settings.exclude_from_capture)
        self._confirm_risky_var = tk.BooleanVar(value=self._settings.confirm_risky)
        self._turbo_var = tk.BooleanVar(value=self._settings.turbo_mode)
        self._auto_start_var = tk.BooleanVar(value=self._settings.auto_start_brain)
        self._hotkey_var = tk.BooleanVar(value=self._settings.hotkey_enabled)

        options = (
            (self._overlay_var, "Show floating Drop overlay pill on desktop"),
            (self._exclude_cap_var, "Hide SkyBlitz windows from screen capture (WDA_EXCLUDEFROMCAPTURE)"),
            (self._confirm_risky_var, "Confirm risky actions before executing"),
            (self._turbo_var, "⚡ Turbo mode (auto-approve normal actions, zero popup wait; DENY rules stay active)"),
            (self._live_var, "Enable Live streaming mode by default"),
            (self._auto_start_var, "Automatically start local SkyBlitz brain on launch"),
            (self._hotkey_var, "Enable global toggle hotkey (Alt+Space / Ctrl+Shift+Space)"),
        )
        for var, label in options:
            ttk.Checkbutton(tab, text=label, variable=var, command=self._apply_behavior_now).pack(
                anchor="w", pady=4
            )

        info_box = tk.Frame(tab, bg=Palette.SURFACE_ELEV, padx=12, pady=10, highlightthickness=1, highlightbackground=Palette.BORDER)
        info_box.pack(fill="x", pady=(18, 0))
        tk.Label(
            info_box,
            text=f"Settings folder: {gui_data_dir()}",
            bg=Palette.SURFACE_ELEV,
            fg=Palette.INK2,
            font=self._fonts.mono_small,
        ).pack(anchor="w")

    def _collect_settings(self) -> GuiSettings:
        info = self._provider_by_name.get(self._provider_var.get()) or self._catalog[0]
        try:
            port = int(self._port_var.get().strip())
        except ValueError:
            port = self._settings.port
        return GuiSettings(
            provider=info.id,
            model=self._model_var.get().strip() or info.default_model,
            mode=self._mode_var.get(),
            host=self._host_var.get().strip() or "127.0.0.1",
            port=port,
            live_enabled=self._live_var.get(),
            overlay_enabled=self._overlay_var.get(),
            exclude_from_capture=self._exclude_cap_var.get(),
            confirm_risky=self._confirm_risky_var.get(),
            turbo_mode=self._turbo_var.get(),
            base_url=self._base_url_var.get().strip(),
            stt_provider=self._stt_var.get().strip() or "off",
            stt_language=self._stt_lang_var.get().strip() or "auto",
            auto_start_brain=self._auto_start_var.get(),
            hotkey_enabled=self._hotkey_var.get(),
            hotkey_combo=self._settings.hotkey_combo,
        ).normalized()

    def _apply_behavior_now(self) -> None:
        self._settings = self._collect_settings()
        save_settings(self._settings)
        self._on_apply_behavior(self._settings)

    def _save_and_restart(self) -> None:
        info = self._provider_by_name.get(self._provider_var.get()) or self._catalog[0]
        new_key = self._key_var.get().strip()
        if new_key and info.key_env:
            try:
                self._key_store.set_key(info.key_env, new_key)
                self._key_var.set("")
            except KeyStorageError as exc:
                messagebox.showerror("Key Storage Error", str(exc), parent=self)
                return
        new_settings = self._collect_settings()
        save_settings(new_settings)
        self._settings = new_settings
        self._sync_provider_ui(info)
        self._on_save_and_restart(new_settings)
        self._on_close()

    # ----------------------------------------------------------- Tab 3: Diagnostics & Logs

    def _build_diagnostics_tab(self) -> None:
        tab = tk.Frame(self._notebook, bg=Palette.SURFACE, padx=14, pady=12)
        self._notebook.add(tab, text="Diagnostics & Logs")

        # Dependency table
        dep_hdr = tk.Frame(tab, bg=Palette.SURFACE)
        dep_hdr.pack(fill="x", pady=(0, 4))
        tk.Label(
            dep_hdr,
            text=f"Python {sys.version.split()[0]} · Dependencies",
            bg=Palette.SURFACE,
            fg=Palette.INK,
            font=self._fonts.small_bold,
        ).pack(side="left")
        ttk.Button(dep_hdr, text="Copy Report", style="Slate.TButton", command=self._copy_report).pack(side="right")
        ttk.Button(dep_hdr, text="Refresh", style="Slate.TButton", command=self._refresh_deps).pack(
            side="right", padx=(0, 6)
        )

        self._dep_tree = ttk.Treeview(
            tab, columns=("status", "detail"), show="tree headings", height=7, style="Dark.Treeview"
        )
        self._dep_tree.heading("#0", text="Package")
        self._dep_tree.heading("status", text="Status")
        self._dep_tree.heading("detail", text="Detail")
        self._dep_tree.column("#0", width=110, anchor="w")
        self._dep_tree.column("status", width=80, anchor="center")
        self._dep_tree.column("detail", width=380, anchor="w")
        self._dep_tree.pack(fill="x", pady=(0, 10))
        self._refresh_deps()

        # Brain stdout/stderr log viewer
        log_hdr = tk.Frame(tab, bg=Palette.SURFACE)
        log_hdr.pack(fill="x", pady=(2, 4))
        tk.Label(
            log_hdr,
            text="Local Brain Logs (stdout / stderr)",
            bg=Palette.SURFACE,
            fg=Palette.INK,
            font=self._fonts.small_bold,
        ).pack(side="left")
        ttk.Button(
            log_hdr,
            text="Clear",
            style="Slate.TButton",
            command=lambda: (self._brain.clear_logs(), self._render_logs()),
        ).pack(side="right")

        log_wrap = tk.Frame(tab, bg=Palette.SURFACE_INPUT, highlightthickness=1, highlightbackground=Palette.BORDER)
        log_wrap.pack(fill="both", expand=True)
        self._log_text = tk.Text(
            log_wrap,
            bg=Palette.SURFACE_INPUT,
            fg=Palette.INK2,
            insertbackground=Palette.INK,
            font=self._fonts.mono_small,
            borderwidth=0,
            wrap="word",
            state="disabled",
            padx=8,
            pady=6,
        )
        sb = ttk.Scrollbar(log_wrap, orient="vertical", command=self._log_text.yview, style="Dark.Vertical.TScrollbar")
        self._log_text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self._log_text.pack(side="left", fill="both", expand=True)
        self._render_logs()

    def _refresh_deps(self) -> None:
        for iid in self._dep_tree.get_children():
            self._dep_tree.delete(iid)
        for name, (ok, detail) in probe_dependencies().items():
            self._dep_tree.insert("", "end", text=name, values=("OK" if ok else "MISSING", detail))

    def _render_logs(self) -> None:
        lines = self._brain.recent_logs()
        self._log_text.configure(state="normal")
        self._log_text.delete("1.0", "end")
        self._log_text.insert("end", "\n".join(lines) if lines else "(no brain output yet)")
        self._log_text.see("end")
        self._log_text.configure(state="disabled")

    def _refresh_logs_loop(self) -> None:
        if not self.winfo_exists():
            return
        self._render_logs()
        self._log_after_id = self.after(1200, self._refresh_logs_loop)

    def _copy_report(self) -> None:
        deps = probe_dependencies()
        dep_lines = [f"- {k}: {'OK' if ok else 'MISSING'} ({d})" for k, (ok, d) in deps.items()]
        report = "\n".join(
            [
                "SkyBlitz Windows GUI Diagnostics Report",
                f"Python: {sys.version}",
                f"Platform: {sys.platform}",
                f"Provider: {self._brain.provider_spec}",
                f"Brain URL: {self._brain.ws_url}",
                f"Brain running: {self._brain.is_running()}",
                f"Stored key names: {', '.join(self._key_store.stored_env_names()) or '(none)'}",
                "",
                "Dependencies:",
                *dep_lines,
                "",
                "Recent Brain Logs:",
                *self._brain.recent_logs()[-80:],
            ]
        )
        safe = redact(report)
        self.clipboard_clear()
        self.clipboard_append(safe)
        messagebox.showinfo("Copied", "Diagnostics report copied to clipboard (keys scrubbed).", parent=self)

    def _on_close(self) -> None:
        for aid in (self._log_after_id, self._conn_poll_after_id):
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
        self._log_after_id = None
        self._conn_poll_after_id = None
        self.destroy()


# --------------------------------------------------------------- Main Application

class FreefallApp:
    """Main SkyBlitz Windows Desktop Application window."""

    def __init__(self, root: tk.Tk | None = None) -> None:
        enable_dpi_awareness()
        self.root = root or tk.Tk()
        self.root.title("SkyBlitz")
        self.root.geometry("760x700")
        self.root.minsize(640, 560)

        self.fonts = Fonts(self.root)
        apply_ttk_theme(self.root, self.fonts)

        self.settings = load_settings()
        self.key_store = KeyStore()
        self.history: list[HistoryEntry] = load_history()

        self._events: "queue.Queue[GuiEvent]" = queue.Queue()
        self._state = "offline"
        self._task_start_ts: float | None = None
        self._active_task_text: str = ""
        self._last_task_text: str = ""
        self._last_error_text: str = ""
        self._last_answer_text: str = ""
        self._steps: list[str] = []
        self._last_latency_ms: float | None = None
        self._pending_confirm: tuple[str, str] | None = None  # (kind: confirm|drive, id)
        self._saved_target_hwnd: int | None = None
        self._breath_phase = 0
        self._closing = False
        self._poll_after_id: str | None = None
        self._timer_after_id: str | None = None
        self._anim_after_id: str | None = None
        self._placeholder_active = True

        # Multi-task queue & instant fast-path worker pool
        self._task_pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="freefall-fast"
        )
        self._tasks: list[_TaskItem] = []
        self._llm_queue: "collections.deque[_TaskItem]" = collections.deque()
        self._active_llm_task: _TaskItem | None = None
        self._task_seq = 0
        self._task_row_widgets: dict[str, dict[str, Any]] = {}

        # Core services
        self.brain = BrainProcess(
            self.settings,
            self.key_store,
            on_exit=lambda code: self._events.put(GuiEvent("brain.exit", {"code": code})),
        )
        self.ws = FreefallWSClient(
            self.brain.ws_url,
            self._events,
            owner_token=None,
            mode=self.settings.mode,
            confirm_risky=self.settings.confirm_risky,
        )
        self.screen_capture = OptionalScreenCapture(on_frame=self.ws.send_frame, fps=1.0)
        self.mic_capture = OptionalMicCapture(
            on_chunk=self.ws.send_audio_chunk,
            on_error=lambda msg: self._events.put(GuiEvent("mic.error", {"message": msg})),
        )
        self.hotkey = GlobalHotkey(
            on_trigger=lambda: self.root.after(0, self.toggle_window_visibility),
            combo=self.settings.hotkey_combo,
        )

        # Build UI
        self._build_ui()
        self.overlay = self._create_overlay()

        # Apply Win32 window styling after handle exists
        self.root.update_idletasks()
        set_window_dark_titlebar(self.root)
        set_exclude_from_capture(self.root, self.settings.exclude_from_capture)

        if self.settings.overlay_enabled:
            self.overlay.set_visible(True)
        if self.settings.hotkey_enabled:
            self.hotkey.start()

        self.root.protocol("WM_DELETE_WINDOW", self.shutdown)
        self._poll_events()
        self._tick_timer()
        self._animate_drop()

        # Pre-warm provider TLS/DNS origin in background so first LLM call is instant.
        self.warm_provider_async()

        # Start local brain automatically unless disabled.
        if self.settings.auto_start_brain:
            self.start_brain_async()
        else:
            self._set_state("offline", "Paused (click Settings)")

    def _create_overlay(self) -> Any:
        if (
            _external_overlay is not None
            and hasattr(_external_overlay, "WindowsOverlay")
            and _external_overlay.is_available()
        ):
            try:
                return _WindowsOverlayAdapter(
                    self.root,
                    on_stop=self._stop_task,
                    on_confirm=self._respond_confirm,
                    exclude_from_capture=self.settings.exclude_from_capture,
                )
            except Exception:
                pass
        return FloatingOverlay(
            self.root,
            self.fonts,
            on_click_open=self._bring_to_front,
            on_confirm=self._respond_confirm,
            exclude_from_capture=self.settings.exclude_from_capture,
        )

    # ----------------------------------------------------------- UI Layout

    def _build_ui(self) -> None:
        outer = tk.Frame(self.root, bg=Palette.BG, padx=16, pady=12)
        outer.pack(fill="both", expand=True)

        # 1. Header
        hdr = tk.Frame(outer, bg=Palette.BG)
        hdr.pack(fill="x", pady=(0, 8))

        self._drop_canvas = tk.Canvas(hdr, width=32, height=32, bg=Palette.BG, highlightthickness=0)
        self._drop_canvas.pack(side="left", padx=(0, 10))
        self._drop_halo = self._drop_canvas.create_oval(2, 2, 30, 30, fill=Palette.CANOPY_SOFT, outline="")
        self._drop_body = self._drop_canvas.create_oval(7, 7, 25, 25, fill=Palette.CANOPY, outline="")
        self._drop_shine = self._drop_canvas.create_oval(11, 10, 16, 15, fill=Palette.CANOPY_HI, outline="")

        title_col = tk.Frame(hdr, bg=Palette.BG)
        title_col.pack(side="left")
        tk.Label(title_col, text="SkyBlitz", bg=Palette.BG, fg=Palette.INK, font=self.fonts.title).pack(anchor="w")
        self._subtitle_lbl = tk.Label(
            title_col, text="Windows Desktop Agent", bg=Palette.BG, fg=Palette.INK3, font=self.fonts.caption
        )
        self._subtitle_lbl.pack(anchor="w")

        # Right header controls
        hdr_right = tk.Frame(hdr, bg=Palette.BG)
        hdr_right.pack(side="right")

        self._status_pill = tk.Label(
            hdr_right,
            text="●  Offline",
            bg=Palette.SURFACE_ELEV,
            fg=Palette.INK2,
            font=self.fonts.badge,
            padx=10,
            pady=4,
        )
        self._status_pill.pack(side="left", padx=(0, 8))

        self._overlay_btn = ttk.Button(
            hdr_right,
            text="Overlay: ON" if self.settings.overlay_enabled else "Overlay: OFF",
            style="Slate.TButton",
            command=self._toggle_overlay,
        )
        self._overlay_btn.pack(side="left", padx=(0, 6))

        ttk.Button(hdr_right, text="Settings", style="Slate.TButton", command=lambda: self.open_settings(0)).pack(
            side="left"
        )

        # 2. Provider / Model Bar
        pbar = tk.Frame(
            outer,
            bg=Palette.SURFACE,
            padx=12,
            pady=7,
            highlightthickness=1,
            highlightbackground=Palette.BORDER,
        )
        pbar.pack(fill="x", pady=(0, 10))

        self._model_chip = tk.Label(
            pbar,
            text="",
            bg=Palette.SURFACE_ELEV,
            fg=Palette.INK,
            font=self.fonts.mono_small,
            padx=8,
            pady=3,
        )
        self._model_chip.pack(side="left")

        self._egress_chip = tk.Label(
            pbar,
            text="",
            bg=Palette.LANDED_SOFT,
            fg=Palette.LANDED,
            font=self.fonts.badge,
            padx=8,
            pady=3,
        )
        self._egress_chip.pack(side="left", padx=(8, 0))

        self._deps_hint = tk.Label(
            pbar,
            text="",
            bg=Palette.SURFACE,
            fg=Palette.HOLD,
            font=self.fonts.caption,
            cursor="hand2",
        )
        self._deps_hint.pack(side="right", padx=(8, 0))
        self._deps_hint.bind("<Button-1>", lambda _e: self.open_settings(2))

        self._latency_lbl = tk.Label(
            pbar,
            text="— ms",
            bg=Palette.SURFACE,
            fg=Palette.INK2,
            font=self.fonts.mono_small,
        )
        self._latency_lbl.pack(side="right")

        self._refresh_provider_bar()

        # 3. Command Input Card
        cmd_card = tk.Frame(
            outer,
            bg=Palette.SURFACE,
            padx=12,
            pady=10,
            highlightthickness=1,
            highlightbackground=Palette.BORDER_STRONG,
        )
        cmd_card.pack(fill="x", pady=(0, 8))

        self._prompt_text = tk.Text(
            cmd_card,
            height=3,
            bg=Palette.SURFACE_INPUT,
            fg=Palette.INK3,
            insertbackground=Palette.INK,
            font=self.fonts.body,
            borderwidth=0,
            relief="flat",
            wrap="word",
            padx=10,
            pady=8,
        )
        self._prompt_text.pack(fill="x", pady=(0, 8))
        self._prompt_text.insert("1.0", PLACEHOLDER_TEXT)
        self._prompt_text.bind("<FocusIn>", self._clear_placeholder)
        self._prompt_text.bind("<FocusOut>", self._restore_placeholder)
        self._prompt_text.bind("<Return>", self._on_prompt_enter)
        self.root.bind("<FocusOut>", self._capture_external_focus)

        action_row = tk.Frame(cmd_card, bg=Palette.SURFACE)
        action_row.pack(fill="x")

        tk.Label(
            action_row,
            text="Enter to run · Shift+Enter newline",
            bg=Palette.SURFACE,
            fg=Palette.INK3,
            font=self.fonts.caption,
        ).pack(side="left")

        self._run_btn = ttk.Button(action_row, text="Run", style="Canopy.TButton", command=self._submit_prompt)
        self._run_btn.pack(side="right")

        self._stop_btn = ttk.Button(action_row, text="Stop", style="Danger.TButton", command=self._stop_task)
        self._stop_btn.pack(side="right", padx=(0, 6))

        self._mic_btn = ttk.Button(action_row, text="Mic", style="Slate.TButton", command=self._toggle_mic)
        self._mic_btn.pack(side="right", padx=(0, 6))

        # 4. Mode Bar
        mbar = tk.Frame(outer, bg=Palette.BG)
        mbar.pack(fill="x", pady=(0, 10))

        self._mode_buttons: dict[str, tk.Button] = {}
        seg_wrap = tk.Frame(mbar, bg=Palette.SURFACE, highlightthickness=1, highlightbackground=Palette.BORDER)
        seg_wrap.pack(side="left")
        for mode_key, mode_label in MODE_LABELS:
            btn = tk.Button(
                seg_wrap,
                text=mode_label,
                command=lambda m=mode_key: self._select_mode(m),
                font=self.fonts.small_bold,
                relief="flat",
                borderwidth=0,
                padx=12,
                pady=5,
                cursor="hand2",
            )
            btn.pack(side="left")
            self._mode_buttons[mode_key] = btn

        self._live_btn = tk.Button(
            mbar,
            text="● Live: OFF",
            command=self._toggle_live,
            font=self.fonts.small_bold,
            relief="flat",
            borderwidth=0,
            padx=12,
            pady=5,
            cursor="hand2",
        )
        self._live_btn.pack(side="right")

        self._turbo_btn = tk.Button(
            mbar,
            text="⚡ Turbo: OFF",
            command=self._toggle_turbo,
            font=self.fonts.small_bold,
            relief="flat",
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
        )
        self._turbo_btn.pack(side="right", padx=(0, 6))
        self._refresh_mode_bar()

        # 5. Inline Confirmation Banner (hidden until confirm.request / drive.request)
        self._confirm_banner = tk.Frame(
            outer,
            bg=Palette.HOLD_SOFT,
            padx=12,
            pady=10,
            highlightthickness=1,
            highlightbackground=Palette.HOLD,
        )
        self._confirm_title = tk.Label(
            self._confirm_banner,
            text="Action requires approval",
            bg=Palette.HOLD_SOFT,
            fg=Palette.HOLD,
            font=self.fonts.small_bold,
        )
        self._confirm_title.pack(anchor="w")
        self._confirm_summary = tk.Label(
            self._confirm_banner,
            text="",
            bg=Palette.HOLD_SOFT,
            fg=Palette.INK,
            font=self.fonts.body,
            wraplength=680,
            justify="left",
        )
        self._confirm_summary.pack(anchor="w", pady=(2, 8))
        cb_row = tk.Frame(self._confirm_banner, bg=Palette.HOLD_SOFT)
        cb_row.pack(anchor="w")
        ttk.Button(cb_row, text="Approve", style="Landed.TButton", command=lambda: self._respond_confirm(True)).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(cb_row, text="Cancel", style="Danger.TButton", command=lambda: self._respond_confirm(False)).pack(
            side="left"
        )

        # 6. Main Content Notebook: Now / History
        self._main_nb = ttk.Notebook(outer)
        self._main_nb.pack(fill="both", expand=True)

        self._build_now_tab()
        self._build_history_tab()

    def _build_now_tab(self) -> None:
        tab = tk.Frame(self._main_nb, bg=Palette.SURFACE, padx=14, pady=12)
        self._main_nb.add(tab, text="Now")

        # Task header row
        top = tk.Frame(tab, bg=Palette.SURFACE)
        top.pack(fill="x", pady=(0, 6))
        self._now_task_lbl = tk.Label(
            top,
            text="No active task",
            bg=Palette.SURFACE,
            fg=Palette.INK,
            font=self.fonts.heading,
            anchor="w",
        )
        self._now_task_lbl.pack(side="left", fill="x", expand=True)
        self._elapsed_lbl = tk.Label(
            top, text="0.0s", bg=Palette.SURFACE, fg=Palette.INK3, font=self.fonts.mono_small
        )
        self._elapsed_lbl.pack(side="right")

        # Multi-Task Queue panel (active + queued + recent tasks)
        q_hdr = tk.Frame(tab, bg=Palette.SURFACE)
        q_hdr.pack(fill="x", pady=(2, 3))
        tk.Label(q_hdr, text="Tasks & Queue", bg=Palette.SURFACE, fg=Palette.INK2, font=self.fonts.small_bold).pack(
            side="left"
        )
        self._queue_count_lbl = tk.Label(
            q_hdr, text="0 tasks", bg=Palette.SURFACE, fg=Palette.INK3, font=self.fonts.caption
        )
        self._queue_count_lbl.pack(side="left", padx=(8, 0))
        ttk.Button(q_hdr, text="Clear Done", style="Slate.TButton", command=self._clear_finished_tasks).pack(
            side="right"
        )

        self._queue_wrap = tk.Frame(
            tab,
            bg=Palette.SURFACE_INPUT,
            highlightthickness=1,
            highlightbackground=Palette.BORDER,
            height=118,
        )
        self._queue_wrap.pack(fill="x", pady=(0, 8))
        self._queue_wrap.pack_propagate(False)

        self._queue_canvas = tk.Canvas(
            self._queue_wrap, bg=Palette.SURFACE_INPUT, highlightthickness=0, borderwidth=0
        )
        self._queue_sb = ttk.Scrollbar(
            self._queue_wrap,
            orient="vertical",
            command=self._queue_canvas.yview,
            style="Dark.Vertical.TScrollbar",
        )
        self._queue_inner = tk.Frame(self._queue_canvas, bg=Palette.SURFACE_INPUT)
        self._queue_canvas_win = self._queue_canvas.create_window((0, 0), window=self._queue_inner, anchor="nw")
        self._queue_inner.bind(
            "<Configure>",
            lambda _e: self._queue_canvas.configure(scrollregion=self._queue_canvas.bbox("all")),
        )
        self._queue_canvas.bind(
            "<Configure>",
            lambda e: self._queue_canvas.itemconfigure(self._queue_canvas_win, width=e.width),
        )
        self._queue_canvas.configure(yscrollcommand=self._queue_sb.set)
        self._queue_sb.pack(side="right", fill="y")
        self._queue_canvas.pack(side="left", fill="both", expand=True)
        self._queue_empty_lbl = tk.Label(
            self._queue_inner,
            text="Queue is empty — submit one or more prompts back-to-back.",
            bg=Palette.SURFACE_INPUT,
            fg=Palette.INK3,
            font=self.fonts.caption,
            padx=8,
            pady=10,
        )
        self._queue_empty_lbl.pack(anchor="w")

        # Answer card (shown/updated when say or say.partial arrives)
        self._answer_card = tk.Frame(
            tab,
            bg=Palette.SURFACE_ELEV,
            padx=12,
            pady=8,
            highlightthickness=1,
            highlightbackground=Palette.BORDER,
        )
        ans_hdr = tk.Frame(self._answer_card, bg=Palette.SURFACE_ELEV)
        ans_hdr.pack(fill="x")
        tk.Label(ans_hdr, text="Agent Answer", bg=Palette.SURFACE_ELEV, fg=Palette.SKY, font=self.fonts.badge).pack(
            side="left"
        )
        ttk.Button(ans_hdr, text="Copy", style="Slate.TButton", command=self._copy_answer).pack(side="right")
        self._answer_lbl = tk.Label(
            self._answer_card,
            text="",
            bg=Palette.SURFACE_ELEV,
            fg=Palette.INK,
            font=self.fonts.body,
            wraplength=650,
            justify="left",
            anchor="w",
        )
        self._answer_lbl.pack(fill="x", pady=(6, 0))

        # Error banner (hidden when no error)
        self._error_card = tk.Frame(
            tab,
            bg=Palette.CUTAWAY_SOFT,
            padx=12,
            pady=8,
            highlightthickness=1,
            highlightbackground=Palette.CUTAWAY,
        )
        self._error_lbl = tk.Label(
            self._error_card,
            text="",
            bg=Palette.CUTAWAY_SOFT,
            fg=Palette.INK,
            font=self.fonts.small,
            wraplength=650,
            justify="left",
            anchor="w",
        )
        self._error_lbl.pack(fill="x", pady=(0, 6))
        err_btns = tk.Frame(self._error_card, bg=Palette.CUTAWAY_SOFT)
        err_btns.pack(anchor="w")
        ttk.Button(err_btns, text="Retry", style="Slate.TButton", command=self._retry_last_task).pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(err_btns, text="Copy Report", style="Slate.TButton", command=self._copy_error_report).pack(
            side="left"
        )

        # Steps timeline
        tk.Label(tab, text="Steps", bg=Palette.SURFACE, fg=Palette.INK2, font=self.fonts.small_bold).pack(
            anchor="w", pady=(8, 4)
        )
        steps_wrap = tk.Frame(tab, bg=Palette.SURFACE_INPUT, highlightthickness=1, highlightbackground=Palette.BORDER)
        steps_wrap.pack(fill="both", expand=True)
        self._steps_text = tk.Text(
            steps_wrap,
            bg=Palette.SURFACE_INPUT,
            fg=Palette.INK2,
            font=self.fonts.mono_small,
            borderwidth=0,
            wrap="word",
            state="disabled",
            padx=10,
            pady=8,
        )
        ssb = ttk.Scrollbar(
            steps_wrap, orient="vertical", command=self._steps_text.yview, style="Dark.Vertical.TScrollbar"
        )
        self._steps_text.configure(yscrollcommand=ssb.set)
        ssb.pack(side="right", fill="y")
        self._steps_text.pack(side="left", fill="both", expand=True)
        self._render_steps()

    def _build_history_tab(self) -> None:
        tab = tk.Frame(self._main_nb, bg=Palette.SURFACE, padx=14, pady=12)
        self._main_nb.add(tab, text="Recent History")

        hdr = tk.Frame(tab, bg=Palette.SURFACE)
        hdr.pack(fill="x", pady=(0, 6))
        tk.Label(
            hdr,
            text="Click any row to rerun it",
            bg=Palette.SURFACE,
            fg=Palette.INK3,
            font=self.fonts.caption,
        ).pack(side="left")
        ttk.Button(hdr, text="Clear History", style="Slate.TButton", command=self._clear_history).pack(side="right")

        cols = ("time", "mode", "status", "duration", "task")
        self._history_tree = ttk.Treeview(tab, columns=cols, show="headings", style="Dark.Treeview")
        self._history_tree.heading("time", text="Time")
        self._history_tree.heading("mode", text="Mode")
        self._history_tree.heading("status", text="Status")
        self._history_tree.heading("duration", text="Duration")
        self._history_tree.heading("task", text="Task / Summary")
        self._history_tree.column("time", width=95, anchor="w")
        self._history_tree.column("mode", width=85, anchor="center")
        self._history_tree.column("status", width=75, anchor="center")
        self._history_tree.column("duration", width=70, anchor="e")
        self._history_tree.column("task", width=360, anchor="w")

        hsb = ttk.Scrollbar(
            tab, orient="vertical", command=self._history_tree.yview, style="Dark.Vertical.TScrollbar"
        )
        self._history_tree.configure(yscrollcommand=hsb.set)
        hsb.pack(side="right", fill="y")
        self._history_tree.pack(side="left", fill="both", expand=True)
        self._history_tree.bind("<Double-1>", self._rerun_selected_history)
        self._history_tree.bind("<ButtonRelease-1>", self._load_selected_history_hint)
        self._render_history()

    # ----------------------------------------------------------- UI helpers

    def _refresh_provider_bar(self) -> None:
        info = get_provider_info(self.settings.provider)
        spec = build_provider_spec(self.settings.provider, self.settings.model)
        self._model_chip.configure(text=spec)

        # Egress indicator
        url = self.settings.base_url or info.default_base_url or ""
        host = (urlsplit(url).hostname or "").lower()
        is_local = info.is_local or host in ("127.0.0.1", "localhost", "::1")
        if is_local:
            self._egress_chip.configure(text="LOCAL", bg=Palette.LANDED_SOFT, fg=Palette.LANDED)
        else:
            label = f"CLOUD · {host}" if host else "CLOUD"
            self._egress_chip.configure(text=label[:28], bg=Palette.SKY_SOFT, fg=Palette.SKY)

        deps = probe_dependencies()
        missing = [name for name in ("mss", "PIL", "sounddevice") if not deps.get(name, (False, ""))[0]]
        if missing:
            self._deps_hint.configure(text=f"Optional missing: {', '.join(missing)}")
        else:
            self._deps_hint.configure(text="")

    def _refresh_mode_bar(self) -> None:
        for mode_key, btn in self._mode_buttons.items():
            if mode_key == self.settings.mode:
                btn.configure(bg=Palette.CANOPY, fg="#FFFFFF", activebackground=Palette.CANOPY_HI)
            else:
                btn.configure(bg=Palette.SURFACE, fg=Palette.INK2, activebackground=Palette.SURFACE_HOVER)
        if self.settings.live_enabled:
            self._live_btn.configure(bg=Palette.SKY_SOFT, fg=Palette.SKY, text="● Live: ON")
        else:
            self._live_btn.configure(bg=Palette.SURFACE, fg=Palette.INK2, text="○ Live: OFF")
        if hasattr(self, "_turbo_btn"):
            if self.settings.turbo_mode:
                self._turbo_btn.configure(bg=Palette.HOLD, fg="#111318", text="⚡ Turbo: ON")
            else:
                self._turbo_btn.configure(bg=Palette.SURFACE, fg=Palette.INK2, text="⚡ Turbo: OFF")

    def _set_state(self, state: str, detail: str = "") -> None:
        self._state = state
        accent, pill_bg, word = buddy_style(state)
        self._status_pill.configure(text=f"●  {word}", bg=pill_bg, fg=accent)
        self._drop_canvas.itemconfigure(self._drop_halo, fill=pill_bg)
        self._drop_canvas.itemconfigure(self._drop_body, fill=accent)
        if detail:
            self._subtitle_lbl.configure(text=detail[:58])
        if hasattr(self, "overlay") and self.overlay is not None:
            try:
                self.overlay.set_status(state, f"SkyBlitz · {word}", detail)
            except Exception:
                pass

    def _animate_drop(self) -> None:
        if self._closing:
            return
        self._breath_phase = (self._breath_phase + 1) % 24
        if self._state in ("thinking", "working", "connecting", "listening"):
            pulse = 1 if (self._breath_phase % 12) < 6 else 0
            pad = 1 + pulse
            self._drop_canvas.coords(self._drop_halo, pad, pad, 32 - pad, 32 - pad)
        else:
            self._drop_canvas.coords(self._drop_halo, 2, 2, 30, 30)
        self._anim_after_id = self.root.after(180, self._animate_drop)

    def _tick_timer(self) -> None:
        if self._closing:
            return
        now = time.monotonic()
        if self._task_start_ts is not None:
            elapsed = max(0.0, now - self._task_start_ts)
            self._elapsed_lbl.configure(text=f"{elapsed:.1f}s")
        # Update live elapsed clocks in the multi-task queue panel without flickering.
        for item in self._tasks:
            refs = self._task_row_widgets.get(item.task_id)
            if not refs:
                continue
            clk = refs["clock"]
            if item.status in ("Running", "Instant") and item.started_ts is not None and item.ended_ts is None:
                clk.configure(text=_format_elapsed((now - item.started_ts) * 1000.0))
            elif item.status == "Queued":
                clk.configure(text=f"wait {(now - item.created_ts):.0f}s")
        self._timer_after_id = self.root.after(100, self._tick_timer)

    def _clear_placeholder(self, _event: Any = None) -> None:
        if self._placeholder_active:
            self._prompt_text.delete("1.0", "end")
            self._prompt_text.configure(fg=Palette.INK)
            self._placeholder_active = False

    def _restore_placeholder(self, _event: Any = None) -> None:
        text = self._prompt_text.get("1.0", "end").strip()
        if not text:
            self._prompt_text.delete("1.0", "end")
            self._prompt_text.insert("1.0", PLACEHOLDER_TEXT)
            self._prompt_text.configure(fg=Palette.INK3)
            self._placeholder_active = True

    def _on_prompt_enter(self, event: tk.Event) -> str | None:
        if event.state & 0x0001:  # Shift pressed -> newline
            return None
        self._submit_prompt()
        return "break"

    def _append_step(self, line: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self._steps.append(f"[{stamp}] {redact(line)}")
        if len(self._steps) > 200:
            self._steps = self._steps[-200:]
        self._render_steps()

    def _render_steps(self) -> None:
        self._steps_text.configure(state="normal")
        self._steps_text.delete("1.0", "end")
        if self._steps:
            self._steps_text.insert("end", "\n".join(self._steps))
            self._steps_text.see("end")
        else:
            self._steps_text.insert("end", "Steps and planned actions will appear here.")
        self._steps_text.configure(state="disabled")

    def _show_answer(self, text: str) -> None:
        self._last_answer_text = text
        if text:
            self._answer_lbl.configure(text=text)
            if not self._answer_card.winfo_ismapped():
                self._answer_card.pack(fill="x", pady=(0, 6))
        else:
            self._answer_card.pack_forget()

    def _show_error(self, text: str) -> None:
        self._last_error_text = redact(text)
        if self._last_error_text:
            self._error_lbl.configure(text=self._last_error_text)
            if not self._error_card.winfo_ismapped():
                self._error_card.pack(fill="x", pady=(0, 6))
        else:
            self._error_card.pack_forget()

    def _render_history(self) -> None:
        for iid in self._history_tree.get_children():
            self._history_tree.delete(iid)
        for idx, item in enumerate(reversed(self.history)):
            t_str = time.strftime("%m-%d %H:%M", time.localtime(item.timestamp))
            label = item.task or item.summary
            self._history_tree.insert(
                "",
                "end",
                iid=str(idx),
                values=(t_str, item.mode, item.status, f"{item.duration_s:.1f}s", label),
            )

    def _load_selected_history_hint(self, _event: Any = None) -> None:
        sel = self._history_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        rev = list(reversed(self.history))
        if 0 <= idx < len(rev):
            entry = rev[idx]
            self._clear_placeholder()
            self._prompt_text.delete("1.0", "end")
            self._prompt_text.insert("1.0", entry.task)
            self._prompt_text.configure(fg=Palette.INK)
            self._placeholder_active = False

    def _rerun_selected_history(self, _event: Any = None) -> None:
        self._load_selected_history_hint()
        self._submit_prompt()

    def _clear_history(self) -> None:
        clear_history()
        self.history = []
        self._render_history()

    # ----------------------------------------------------------- Actions

    def _select_mode(self, mode: str) -> None:
        if mode not in VALID_MODES:
            return
        self.settings.mode = mode
        save_settings(self.settings)
        self.ws.update_config(mode=mode)
        self.ws.send_mode(mode)
        self._refresh_mode_bar()
        self._append_step(f"mode switched to {mode}")

    def _maybe_run_live_fast_action(self, text: str) -> None:
        """Ultra-fast <50 ms bypass for spoken Live commands like 'Open Notepad.'."""
        clean = text.strip().rstrip(".!?")
        if not clean or not _match_fast_action(clean):
            return
        norm_key = clean.casefold()
        now = time.monotonic()
        recent = getattr(self, "_live_fast_recent", None)
        if recent is None:
            recent = {}
            self._live_fast_recent = recent
        if now - recent.get(norm_key, 0.0) < 5.0:
            return
        recent[norm_key] = now
        self._append_step(f"⚡ instant voice: {clean}")
        item = self._new_task_item(clean, "instant", kind="instant", status="Instant")
        item.started_ts = now
        self._render_task_queue()
        fut = self._task_pool.submit(_run_fast_action, clean)
        item.future = fut

        def _done_cb(f: Any, tid: str = item.task_id) -> None:
            if f.cancelled():
                return
            try:
                result = f.result()
            except Exception as exc:
                result = {
                    "matched": True,
                    "ok": False,
                    "summary": redact(str(exc)),
                    "detail": "",
                    "elapsed_ms": 0.0,
                }
            self._events.put(GuiEvent("fast.done", {"task_id": tid, **result}))

        fut.add_done_callback(_done_cb)

    def _toggle_turbo(self) -> None:
        self.settings.turbo_mode = not self.settings.turbo_mode
        if self.settings.turbo_mode:
            self.settings.confirm_risky = False
        save_settings(self.settings)
        self.ws.update_config(confirm_risky=False if self.settings.turbo_mode else self.settings.confirm_risky)
        self._refresh_mode_bar()
        self._append_step(
            "⚡ Turbo ON (auto-approve normal actions; hard safety DENY rules stay active)"
            if self.settings.turbo_mode
            else "Turbo OFF (confirmations restored)"
        )

    def _toggle_live(self) -> None:
        new_val = not self.settings.live_enabled
        self.settings.live_enabled = new_val
        save_settings(self.settings)
        self._refresh_mode_bar()
        if new_val:
            if self.settings.stt_provider == "whisper-local":
                self.settings.stt_provider = "off"
                save_settings(self.settings)
                self._append_step("Live mode needs cloud audio: switched STT off (restart brain if needed)")
            ok = self.ws.set_live(True)
            if not ok:
                self._append_step("Live requested (will apply when connected)")
            else:
                self._append_step("Live mode requested")
            cap_ok, cap_msg = self.screen_capture.start()
            if not cap_ok:
                self._append_step(f"screen capture unavailable: {cap_msg}")
        else:
            self.ws.set_live(False)
            self._append_step("Live mode off")

    def _toggle_overlay(self) -> None:
        self.settings.overlay_enabled = not self.settings.overlay_enabled
        save_settings(self.settings)
        self._overlay_btn.configure(text="Overlay: ON" if self.settings.overlay_enabled else "Overlay: OFF")
        self.overlay.set_visible(self.settings.overlay_enabled)

    def _toggle_mic(self) -> None:
        if self.mic_capture.running:
            self.mic_capture.stop()
            self.ws.send_audio_end()
            self._mic_btn.configure(text="Mic")
            self._append_step("microphone stopped")
            return
        ok, msg = self.mic_capture.start()
        if not ok:
            self._append_step(f"microphone: {msg}")
            self._show_error(msg)
            return
        self.screen_capture.start()
        self._mic_btn.configure(text="Stop Mic")
        self._set_state("listening", "Microphone active")
        self._append_step("microphone listening")

    def _new_task_item(self, text: str, mode: str, kind: str, status: str) -> _TaskItem:
        self._task_seq += 1
        item = _TaskItem(
            task_id=f"t{self._task_seq}",
            text=text,
            mode=mode,
            kind=kind,
            status=status,
            created_ts=time.monotonic(),
        )
        self._tasks.insert(0, item)
        if len(self._tasks) > 40:
            self._tasks = self._tasks[:40]
        return item

    def _render_task_queue(self) -> None:
        if not hasattr(self, "_queue_inner"):
            return
        for child in self._queue_inner.winfo_children():
            child.destroy()
        self._task_row_widgets.clear()

        total = len(self._tasks)
        active = sum(1 for t in self._tasks if t.status in ("Instant", "Running", "Queued"))
        self._queue_count_lbl.configure(text=f"{active} active · {total} total" if active else f"{total} tasks")

        if not self._tasks:
            lbl = tk.Label(
                self._queue_inner,
                text="Queue is empty — submit one or more prompts back-to-back.",
                bg=Palette.SURFACE_INPUT,
                fg=Palette.INK3,
                font=self.fonts.caption,
                padx=8,
                pady=10,
            )
            lbl.pack(anchor="w")
            return

        now = time.monotonic()
        for item in self._tasks:
            row = tk.Frame(self._queue_inner, bg=Palette.SURFACE_INPUT, padx=6, pady=3)
            row.pack(fill="x", pady=1)

            fg, bg = _TASK_CHIP_COLORS.get(item.status, (Palette.INK2, Palette.SURFACE_ELEV))
            chip_text = f"⚡ {item.status}" if item.kind == "instant" and item.status in ("Instant", "Done") else item.status
            chip = tk.Label(
                row,
                text=chip_text,
                bg=bg,
                fg=fg,
                font=self.fonts.badge,
                width=9,
                padx=4,
                pady=2,
            )
            chip.pack(side="left", padx=(0, 6))

            display_text = item.text if len(item.text) <= 56 else item.text[:55] + "…"
            title_lbl = tk.Label(
                row,
                text=display_text,
                bg=Palette.SURFACE_INPUT,
                fg=Palette.INK if item.status in ("Instant", "Running", "Queued") else Palette.INK2,
                font=self.fonts.small,
                anchor="w",
            )
            title_lbl.pack(side="left", fill="x", expand=True)

            if item.elapsed_ms is not None:
                clock_txt = _format_elapsed(item.elapsed_ms)
            elif item.status in ("Running", "Instant") and item.started_ts is not None:
                clock_txt = _format_elapsed((now - item.started_ts) * 1000.0)
            elif item.status == "Queued":
                clock_txt = f"wait {(now - item.created_ts):.0f}s"
            else:
                clock_txt = "—"
            clock_lbl = tk.Label(
                row,
                text=clock_txt,
                bg=Palette.SURFACE_INPUT,
                fg=Palette.INK3,
                font=self.fonts.mono_small,
                width=8,
                anchor="e",
            )
            clock_lbl.pack(side="left", padx=(4, 6))

            rerun_btn = ttk.Button(
                row,
                text="Re-run",
                style="Slate.TButton",
                command=lambda txt=item.text: self._enqueue_task(txt),
            )
            rerun_btn.pack(side="right", padx=(4, 0))

            can_cancel = item.status in ("Queued", "Running", "Instant")
            cancel_btn = ttk.Button(
                row,
                text="Cancel",
                style="Slate.TButton",
                command=lambda tid=item.task_id: self._cancel_task(tid),
            )
            if not can_cancel:
                cancel_btn.configure(state="disabled")
            cancel_btn.pack(side="right")

            self._task_row_widgets[item.task_id] = {"chip": chip, "clock": clock_lbl, "row": row}

    def _clear_finished_tasks(self) -> None:
        self._tasks = [t for t in self._tasks if t.status in ("Instant", "Running", "Queued")]
        self._render_task_queue()

    def _find_task(self, task_id: str) -> _TaskItem | None:
        for item in self._tasks:
            if item.task_id == task_id:
                return item
        return None

    def _cancel_task(self, task_id: str) -> None:
        item = self._find_task(task_id)
        if item is None:
            return
        if item.status == "Queued":
            try:
                self._llm_queue.remove(item)
            except ValueError:
                pass
            item.status = "Cancelled"
            item.ended_ts = time.monotonic()
            item.elapsed_ms = (item.ended_ts - item.created_ts) * 1000.0
            self._append_step(f"cancelled queued task: {item.text}")
            self._render_task_queue()
        elif item.status == "Instant":
            if item.future is not None:
                item.future.cancel()
            item.status = "Cancelled"
            item.ended_ts = time.monotonic()
            if item.started_ts is not None:
                item.elapsed_ms = (item.ended_ts - item.started_ts) * 1000.0
            self._append_step(f"cancelled instant task: {item.text}")
            self._render_task_queue()
        elif item.status == "Running" and self._active_llm_task is item:
            self._stop_task()

    def _enqueue_task(self, text: str) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        self._last_task_text = clean
        self._main_nb.select(0)

        # Ultra-fast path: match local actions before ever touching the LLM brain!
        if _match_fast_action(clean):
            item = self._new_task_item(clean, self.settings.mode, kind="instant", status="Instant")
            item.started_ts = time.monotonic()
            self._now_task_lbl.configure(text=f"⚡ Instant · {clean[:72]}")
            self._append_step(f"⚡ instant: {clean}")
            self._render_task_queue()
            fut = self._task_pool.submit(_run_fast_action, clean)
            item.future = fut

            def _done_cb(f: "concurrent.futures.Future[dict[str, Any]]", tid: str = item.task_id) -> None:
                if f.cancelled():
                    return
                try:
                    result = f.result()
                except Exception as exc:
                    result = {
                        "matched": True,
                        "ok": False,
                        "summary": redact(str(exc)),
                        "detail": "",
                        "elapsed_ms": 0.0,
                    }
                self._events.put(GuiEvent("fast.done", {"task_id": tid, **result}))

            fut.add_done_callback(_done_cb)
            return

        # Standard LLM task path (non-blocking FIFO queue).
        item = self._new_task_item(clean, self.settings.mode, kind="llm", status="Queued")
        self._llm_queue.append(item)
        self._render_task_queue()
        if not self.ws.connected:
            self._show_error("Queued — waiting for brain connection (check Settings if offline).")
        self._drain_llm_queue()

    def _drain_llm_queue(self) -> None:
        if self._closing or self._active_llm_task is not None or not self._llm_queue:
            return
        if not self.ws.connected:
            return

        item = self._llm_queue.popleft()
        item.status = "Running"
        item.started_ts = time.monotonic()
        self._active_llm_task = item

        # Save/restore previous foreground window before sending Drive commands.
        if item.mode == "drive" and self._saved_target_hwnd:
            restore_foreground_hwnd(self._saved_target_hwnd)

        self._active_task_text = item.text
        self._last_task_text = item.text
        self._task_start_ts = item.started_ts
        self._steps.clear()
        self._show_error("")
        self._show_answer("")
        self._now_task_lbl.configure(text=item.text[:90])
        self._append_step(f"sent ({item.mode}): {item.text}")
        self._set_state("thinking", "Sending to brain…")
        self._render_task_queue()

        sent = self.ws.send_task(item.text, item.mode)
        if not sent:
            item.status = "Error"
            item.ended_ts = time.monotonic()
            item.elapsed_ms = 0.0
            self._active_llm_task = None
            self._task_start_ts = None
            self._show_error("Could not send task — WebSocket disconnected.")
            self._render_task_queue()

    def _submit_prompt(self) -> None:
        if self._placeholder_active:
            return
        text = self._prompt_text.get("1.0", "end").strip()
        if not text:
            return
        self._prompt_text.delete("1.0", "end")
        self._restore_placeholder()
        # Allow multi-line / semicolon-separated batch commands in a single message!
        lines = [ln.strip() for ln in text.replace(";", "\n").splitlines() if ln.strip()]
        if len(lines) > 1:
            self._append_step(f"⚡ batch queued: {len(lines)} commands")
            for line in lines:
                self._enqueue_task(line)
        else:
            self._enqueue_task(text)

    def _retry_last_task(self) -> None:
        if not self._last_task_text:
            return
        self._enqueue_task(self._last_task_text)

    def _stop_task(self) -> None:
        if self._active_llm_task is not None:
            self._active_llm_task.status = "Cancelled"
            self._active_llm_task.ended_ts = time.monotonic()
            if self._active_llm_task.started_ts is not None:
                self._active_llm_task.elapsed_ms = (
                    self._active_llm_task.ended_ts - self._active_llm_task.started_ts
                ) * 1000.0
            self._active_llm_task = None
        self.ws.send_stop()
        self.mic_capture.stop()
        self._mic_btn.configure(text="Mic")
        self._append_step("stop requested")
        self._set_state("paused", "Stopped by user")
        self._hide_confirm()
        self._render_task_queue()

    def _copy_answer(self) -> None:
        if self._last_answer_text:
            self.root.clipboard_clear()
            self.root.clipboard_append(self._last_answer_text)

    def _copy_error_report(self) -> None:
        report = "\n".join(
            [
                f"SkyBlitz Error Report ({self.brain.provider_spec})",
                f"Mode: {self.settings.mode}",
                f"Error: {self._last_error_text}",
                "",
                "Recent Brain Logs:",
                *self.brain.recent_logs()[-40:],
            ]
        )
        self.root.clipboard_clear()
        self.root.clipboard_append(redact(report))

    def _show_confirm(self, kind: str, req_id: str, summary: str) -> None:
        self._pending_confirm = (kind, req_id)
        title = "Drive Control Requested" if kind == "drive" else "Confirm Risky Action"
        self._confirm_title.configure(text=title)
        self._confirm_summary.configure(text=summary)
        self._confirm_banner.pack(fill="x", pady=(0, 8), before=self._main_nb)
        self._set_state("waiting", title)
        self.overlay.show_confirm(summary)

    def _hide_confirm(self) -> None:
        self._pending_confirm = None
        self._confirm_banner.pack_forget()
        self.overlay.hide_confirm()

    def _respond_confirm(self, approved: bool) -> None:
        pending = self._pending_confirm
        if not pending:
            return
        kind, req_id = pending
        self._hide_confirm()
        if kind == "drive":
            self.ws.send_drive_reply(req_id, approved)
            self._append_step(f"drive request {'approved' if approved else 'denied'}")
        else:
            self.ws.send_confirm(req_id, approved)
            self._append_step(f"confirmation {'approved' if approved else 'denied'}")

    def _record_history(self, status: str, summary: str = "") -> None:
        duration = (time.monotonic() - self._task_start_ts) if self._task_start_ts is not None else 0.0
        task_text = self._active_task_text or self._last_task_text
        if not task_text:
            return
        self.history = append_history(
            HistoryEntry(
                timestamp=time.time(),
                task=task_text,
                mode=self.settings.mode,
                status=status,
                duration_s=duration,
                summary=summary or self._last_answer_text[:200],
            )
        )
        self._render_history()

    # ----------------------------------------------------------- Brain lifecycle

    def warm_provider_async(self) -> None:
        """Warm DNS/TCP/TLS for the configured provider origin in the background."""
        provider = self.settings.provider
        base_url = self.settings.base_url

        def _worker() -> None:
            ok, ms = warm_provider_origin(provider, base_url=base_url, timeout=3.0)
            if ok and ms > 0 and not self._closing:
                self._events.put(GuiEvent("provider.warmed", {"ms": ms, "provider": provider}))

        threading.Thread(target=_worker, name="freefall-warm-origin", daemon=True).start()

    def start_brain_async(self) -> None:
        self._set_state("connecting", f"Starting {self.settings.provider}…")
        threading.Thread(target=self._start_brain_worker, name="freefall-brain-start", daemon=True).start()

    def _start_brain_worker(self) -> None:
        try:
            self.brain.update_settings(self.settings)
            self.brain.start(wait_timeout=8.0)
        except Exception as exc:
            self._events.put(GuiEvent("brain.error", {"message": redact(str(exc))}))
            return
        self.ws.update_config(
            url=self.brain.ws_url,
            owner_token=self.brain.owner_token,
            mode=self.settings.mode,
            confirm_risky=self.settings.confirm_risky,
        )
        self.ws.start()

    def _restart_brain_with_settings(self, new_settings: GuiSettings) -> None:
        self.settings = new_settings.normalized()
        self._refresh_provider_bar()
        self._refresh_mode_bar()
        self._apply_behavior(self.settings)
        self.warm_provider_async()
        self._set_state("connecting", "Restarting brain…")

        def _worker() -> None:
            self.ws.close()
            try:
                self.brain.restart(self.settings, wait_timeout=8.0)
            except Exception as exc:
                self._events.put(GuiEvent("brain.error", {"message": redact(str(exc))}))
                return
            self.ws.update_config(
                url=self.brain.ws_url,
                owner_token=self.brain.owner_token,
                mode=self.settings.mode,
                confirm_risky=self.settings.confirm_risky,
            )
            self.ws.start()

        threading.Thread(target=_worker, name="freefall-brain-restart", daemon=True).start()

    def _apply_behavior(self, new_settings: GuiSettings) -> None:
        self.settings = new_settings.normalized()
        self._overlay_btn.configure(text="Overlay: ON" if self.settings.overlay_enabled else "Overlay: OFF")
        self.overlay.set_visible(self.settings.overlay_enabled)
        self.overlay.set_exclude_from_capture(self.settings.exclude_from_capture)
        set_exclude_from_capture(self.root, self.settings.exclude_from_capture)
        self.ws.update_config(mode=self.settings.mode, confirm_risky=self.settings.confirm_risky)
        self._refresh_mode_bar()
        if self.settings.hotkey_enabled:
            self.hotkey.start()
        else:
            self.hotkey.stop()

    def open_settings(self, initial_tab: int = 0) -> None:
        SettingsDialog(
            self.root,
            self.fonts,
            self.settings,
            self.key_store,
            self.brain,
            on_save_and_restart=self._restart_brain_with_settings,
            on_apply_behavior=self._apply_behavior,
            initial_tab=initial_tab,
        )

    def _bring_to_front(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _capture_external_focus(self, _event: Any = None) -> None:
        if self._closing:
            return
        cur = get_foreground_hwnd()
        if cur:
            from .theme import widget_hwnd

            if cur != widget_hwnd(self.root):
                self._saved_target_hwnd = cur

    def toggle_window_visibility(self) -> None:
        if self.root.state() == "withdrawn" or not self.root.winfo_viewable():
            self._bring_to_front()
        else:
            # Capture currently focused app before hiding/returning
            self._saved_target_hwnd = get_foreground_hwnd()
            self.root.withdraw()

    # ----------------------------------------------------------- Event loop

    def _poll_events(self) -> None:
        if self._closing:
            return
        try:
            while True:
                ev = self._events.get_nowait()
                self._handle_event(ev)
        except queue.Empty:
            pass
        self._poll_after_id = self.root.after(16, self._poll_events)

    def _handle_event(self, ev: GuiEvent) -> None:
        k = ev.kind
        p = ev.payload

        if k == "ws.status":
            state = str(p.get("state") or "offline")
            err = str(p.get("error") or "")
            if state == "ready":
                self._set_state("ready", f"Connected · {self.brain.ws_url}")
                self._show_error("")
                self._drain_llm_queue()
            elif state == "connecting":
                self._set_state("connecting", f"Connecting to {self.brain.port}…")
            else:
                self._set_state("offline", "Disconnected (retrying…)" if not err else "Offline")
        elif k == "provider.warmed":
            ms = p.get("ms")
            if isinstance(ms, (int, float)) and self._last_latency_ms is None:
                self._latency_lbl.configure(text=f"warm {ms:.0f} ms")
        elif k == "fast.done":
            tid = str(p.get("task_id") or "")
            item = self._find_task(tid)
            matched = bool(p.get("matched"))
            ok = bool(p.get("ok"))
            summary = str(p.get("summary") or "")
            detail = str(p.get("detail") or "")
            elapsed_ms = float(p.get("elapsed_ms") or 0.0)
            if item is not None:
                if not matched:
                    # Fall back cleanly to the LLM queue if matcher returned True but executor declined.
                    item.kind = "llm"
                    item.status = "Queued"
                    self._llm_queue.append(item)
                    self._render_task_queue()
                    self._drain_llm_queue()
                    return
                item.ended_ts = time.monotonic()
                item.elapsed_ms = elapsed_ms
                item.status = "Done" if ok else "Error"
                item.summary = summary
                item.detail = detail
            badge = f"⚡ Instant · {elapsed_ms:.0f} ms"
            msg = f"{badge} — {summary}" if summary else badge
            self._now_task_lbl.configure(text=msg[:96])
            self._elapsed_lbl.configure(text=_format_elapsed(elapsed_ms))
            self._append_step(msg + (f" ({detail})" if detail else ""))
            if ok:
                self._show_error("")
                self._show_answer(f"{msg}\n{detail}".strip())
                self._set_state("done", badge)
            else:
                self._show_error(msg)
                self._set_state("error", "Instant action failed")
            if hasattr(self, "overlay") and self.overlay is not None:
                try:
                    self.overlay.set_caption(msg, kind="say" if ok else "error")
                except Exception:
                    pass
            task_text = item.text if item is not None else self._last_task_text
            if task_text:
                self.history = append_history(
                    HistoryEntry(
                        timestamp=time.time(),
                        task=task_text,
                        mode=item.mode if item is not None else self.settings.mode,
                        status="done" if ok else "error",
                        duration_s=elapsed_ms / 1000.0,
                        summary=msg[:200],
                    )
                )
                self._render_history()
            self._render_task_queue()
        elif k == "session.created":
            prov = str(p.get("provider") or self.brain.provider_spec)
            missing_env = p.get("missing_key_env")
            self._append_step(f"session ready ({prov})")
            if missing_env:
                self._show_error(f"Missing API key: {missing_env}. Open Settings > Provider & Keys to add it.")
            if self.settings.live_enabled:
                if self.settings.stt_provider == "whisper-local":
                    self.settings.live_enabled = False
                    save_settings(self.settings)
                    self._refresh_mode_bar()
                    self._append_step("Live skipped: 'whisper-local' keeps voice local (switch STT off or press Live again to stream)")
                else:
                    self.ws.set_live(True)
            # Keep screen frames streaming so both regular (text/Mic) and Live tasks have frames immediately.
            cap_ok, cap_msg = self.screen_capture.start()
            if not cap_ok:
                self._append_step(f"screen capture unavailable: {cap_msg}")
            self._drain_llm_queue()
        elif k == "brain.error":
            msg = str(p.get("message") or "Brain failed to start")
            self._set_state("error", "Brain error")
            self._show_error(msg)
            self._append_step(f"brain error: {msg}")
        elif k == "brain.exit":
            if not self._closing:
                self._set_state("offline", f"Brain exited (code={p.get('code')})")
        elif k == "computer.label.updated":
            label = str(p.get("label") or "")
            detail = str(p.get("detail") or "")
            bstate = buddy_state_from_label(label)
            if bstate == "listening" and not self.mic_capture.running:
                bstate = "ready"
            self._set_state(bstate, detail or label)
            if label:
                self._append_step(f"status: {label}" + (f" — {detail}" if detail else ""))
        elif k == "cmd.failed":
            err = str(p.get("error") or "command failed")
            self._append_step(f"cmd failed: {err}")
        elif k == "computer.commands":
            for cmd in p.get("cmds") or []:
                if isinstance(cmd, dict):
                    line = str(cmd.get("line") or "")
                    mode = str(cmd.get("mode") or "")
                    self._append_step(f"cmd [{mode}]: {line}")
        elif k == "caption":
            text = str(p.get("text") or "")
            kind = str(p.get("kind") or "say")
            if text and hasattr(self, "overlay") and self.overlay is not None:
                try:
                    self.overlay.set_caption(text, kind=kind)
                except Exception:
                    pass
        elif k == "ripple":
            x, y = p.get("x"), p.get("y")
            if isinstance(x, (int, float)) and isinstance(y, (int, float)) and hasattr(self, "overlay") and self.overlay is not None:
                try:
                    self.overlay.add_ripple(float(x), float(y), color=p.get("color"))
                except Exception:
                    pass
        elif k == "target":
            x, y = p.get("x"), p.get("y")
            if isinstance(x, (int, float)) and isinstance(y, (int, float)) and hasattr(self, "overlay") and self.overlay is not None:
                try:
                    self.overlay.set_target(float(x), float(y), label=str(p.get("label") or ""))
                except Exception:
                    pass
        elif k == "draw.item":
            if hasattr(self, "overlay") and self.overlay is not None:
                try:
                    if str(p.get("kind") or "") == "clear":
                        self.overlay.clear_draws()
                    else:
                        self.overlay.add_draw(**p)
                except Exception:
                    pass
        elif k == "say.partial":
            text = str(p.get("text") or "")
            if p.get("withdrawn"):
                self._show_answer("")
            elif text:
                self._show_answer(text)
                if hasattr(self, "overlay") and self.overlay is not None:
                    try:
                        self.overlay.set_caption(text, kind="say")
                    except Exception:
                        pass
        elif k == "say":
            text = str(p.get("text") or "")
            if text:
                self._show_answer(text)
                self._append_step(f"say: {text}")
                if hasattr(self, "overlay") and self.overlay is not None:
                    try:
                        self.overlay.set_caption(text, kind="say")
                    except Exception:
                        pass
        elif k == "confirm.request":
            cid = str(p.get("confirm_id") or "")
            summary = str(p.get("summary") or "Approve this action?")
            if self.settings.turbo_mode and cid:
                self.ws.send_confirm(cid, True)
                self._append_step(f"⚡ turbo auto-approved: {summary}")
            else:
                self._show_confirm("confirm", cid, summary)
        elif k == "drive.request":
            rid = str(p.get("request_id") or "")
            summary = str(p.get("summary") or "Allow Drive control for this task?")
            if self.settings.turbo_mode and rid:
                self.ws.send_drive_reply(rid, True)
                self._append_step(f"⚡ turbo auto-approved Drive: {summary}")
            else:
                self._show_confirm("drive", rid, summary)
        elif k == "drive.answered":
            self._hide_confirm()
        elif k == "task.updated":
            state = str(p.get("state") or "")
            title = str(p.get("title") or "")
            if state == "active":
                if self._task_start_ts is None:
                    self._task_start_ts = time.monotonic()
                if title:
                    self._now_task_lbl.configure(text=title[:90])
                if self._active_llm_task is not None:
                    self._active_llm_task.status = "Running"
                    self._render_task_queue()
                self._set_state("working", title[:50])
            elif state in ("done", "stopped"):
                status_word = "done" if state == "done" else "stopped"
                now = time.monotonic()
                if self._active_llm_task is not None:
                    self._active_llm_task.status = "Done" if state == "done" else "Cancelled"
                    self._active_llm_task.ended_ts = now
                    if self._active_llm_task.started_ts is not None:
                        self._active_llm_task.elapsed_ms = (now - self._active_llm_task.started_ts) * 1000.0
                    self._active_llm_task = None
                self._record_history(status_word, title)
                self._append_step(f"task {status_word}")
                self._task_start_ts = None
                self._active_task_text = ""
                self._hide_confirm()
                self._set_state("done" if state == "done" else "paused", f"Task {status_word}")
                self._render_task_queue()
                self._drain_llm_queue()
        elif k == "clock.report":
            inf = p.get("inf")
            if isinstance(inf, (int, float)):
                self._last_latency_ms = float(inf)
                self._latency_lbl.configure(text=f"{inf:.0f} ms")
        elif k == "live.state":
            on = bool(p.get("on"))
            err = p.get("error")
            if err:
                self._append_step(f"live error: {err}")
                self._show_error(f"Live: {err}")
                self.settings.live_enabled = False
                self._refresh_mode_bar()
            else:
                self._append_step(f"live {'on' if on else 'off'}")
        elif k == "live.transcript":
            role = str(p.get("role") or "agent")
            text = str(p.get("text") or "")
            if text:
                self._append_step(f"live [{role}]: {text}")
                if role == "user":
                    self._maybe_run_live_fast_action(text)
                elif role == "agent":
                    self._show_answer(text)
                if hasattr(self, "overlay") and self.overlay is not None:
                    try:
                        self.overlay.set_caption(text, kind="hear" if role == "user" else "say")
                    except Exception:
                        pass
        elif k == "ink.draw":
            shape = p.get("shape")
            if shape:
                self._append_step(f"ink: {shape}")
                if hasattr(self, "overlay") and self.overlay is not None and not p.get("_drawn"):
                    try:
                        if str(shape).strip().lower() == "clear":
                            self.overlay.clear_draws()
                        else:
                            params = p.get("params") if isinstance(p.get("params"), dict) else {}
                            ttl_ms = p.get("ttl_ms")
                            ttl = (float(ttl_ms) / 1000.0) if isinstance(ttl_ms, (int, float)) and ttl_ms > 0 else 5.0
                            kw: dict[str, Any] = {
                                "kind": "box" if str(shape).lower() == "rect" else str(shape).lower(),
                                "color": str(p.get("color") or "#FF6233"),
                                "ttl": ttl,
                            }
                            for key in ("x", "y", "w", "h", "r", "x1", "y1", "x2", "y2", "step", "width"):
                                if key in params and isinstance(params[key], (int, float)):
                                    kw[key] = float(params[key])
                            for key in ("label", "text", "item_id"):
                                if key in params and params[key] is not None:
                                    kw[key] = str(params[key])
                            self.overlay.add_draw(**kw)
                    except Exception:
                        pass
        elif k in ("error", "ws.error", "mic.error"):
            msg = str(p.get("message") or p.get("code") or "Unknown error")
            if self._active_llm_task is not None:
                now = time.monotonic()
                self._active_llm_task.status = "Error"
                self._active_llm_task.ended_ts = now
                if self._active_llm_task.started_ts is not None:
                    self._active_llm_task.elapsed_ms = (now - self._active_llm_task.started_ts) * 1000.0
                self._active_llm_task = None
            self._set_state("error", "Error")
            self._show_error(msg)
            self._append_step(f"error: {msg}")
            if self._task_start_ts is not None:
                self._record_history("error", msg)
                self._task_start_ts = None
            self._render_task_queue()
            self._drain_llm_queue()

    # ----------------------------------------------------------- Shutdown

    def shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
        for aid in (self._poll_after_id, self._timer_after_id, self._anim_after_id):
            if aid is not None:
                try:
                    self.root.after_cancel(aid)
                except Exception:
                    pass
        try:
            self.hotkey.stop()
        except Exception:
            pass
        try:
            self.mic_capture.stop()
        except Exception:
            pass
        try:
            self.screen_capture.stop()
        except Exception:
            pass
        try:
            self._task_pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        try:
            self.ws.close(timeout=1.5)
        except Exception:
            pass
        try:
            self.brain.stop(timeout=2.0)
        except Exception:
            pass
        try:
            self.overlay.destroy()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass


# --------------------------------------------------------------- Entry points

def launch_gui() -> int:
    """Create and run the SkyBlitz Windows Desktop GUI."""
    enable_dpi_awareness()
    root = tk.Tk()
    _app = FreefallApp(root)
    root.mainloop()
    return 0


def main() -> int:
    return launch_gui()
