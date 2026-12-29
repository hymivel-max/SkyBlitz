"""Sleek 60 FPS animated PySide6 SkyBlitz Windows Desktop App.

Provides:
- ``QtFreefallApp``: Main glassmorphic dark-first ``QMainWindow`` with 60 FPS
  animations, multi-task queue + instant fast-action worker pool, live voice
  ``<30 ms`` fast-action hook, inline animated confirmation card, system tray
  icon, and floating overlay integration.
- ``QtSettingsDialog``: Tabbed settings dialog with DPAPI key management,
  threaded provider connection testing with live RTT latency, behavior/overlay
  toggles, and live diagnostics/logs.
- ``launch_qt_gui()``: Entry point ensuring Win32 DPI awareness is enabled
  before ``QApplication`` construction.
"""

from __future__ import annotations

import collections
import concurrent.futures
import html
import math
import queue
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlsplit

from .folder_analyzer import analyze_folder
from .non_display_manager import (
    BackgroundSnapshot,
    NonDisplayResult,
    get_non_display_manager,
    system_resource_usage,
)
from .skill_loader import get_skill_manager
from .skyblitz_cursor import CursorEvent, get_cursor

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPropertyAnimation,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QFocusEvent,
    QFont,
    QKeyEvent,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSystemTrayIcon,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..redact import redact
from .brain_process import BrainProcess
from .fast_actions import execute_fast_action, match_fast_action
from .qt_overlay import QtWindowsOverlay
from .qt_widgets import (
    QT_STYLESHEET,
    AnimatedDropWidget,
    StatusPillWidget,
    VoiceWaveformWidget,
    apply_dark_titlebar,
    create_app_icon,
    create_tray_icon,
    set_exclude_from_capture,
)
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
    Palette as _ThemePalette,
    buddy_state_from_label,
    buddy_style,
    enable_dpi_awareness,
    get_foreground_hwnd,
    restore_foreground_hwnd,
)
from .ws_client import (
    FreefallWSClient,
    GuiEvent,
    OptionalMicCapture,
    OptionalScreenCapture,
    probe_dependencies,
)
from .voice_out import WindowsTTS

# Safe import of Win32 GlobalHotkey from app_window with graceful fallback.
try:
    from .app_window import GlobalHotkey
except Exception:  # pragma: no cover - fallback when tkinter/app_window is unavailable

    class GlobalHotkey:  # type: ignore[no-redef]
        def __init__(self, on_trigger: Callable[[], None], combo: str = "Alt+Space") -> None:
            self._on_trigger = on_trigger
            self._combo = combo
            self.active_combo: str | None = None

        def start(self) -> bool:
            return False

        def stop(self) -> None:
            self.active_combo = None


class Palette(_ThemePalette):
    """Obsidian midnight-glass color tokens for the flagship PySide6 desktop shell."""

    # Brand & semantic accents
    CANOPY = "#FF6233"
    CANOPY_HI = "#FF845C"
    CANOPY_DEEP = "#E0491B"
    CANOPY_SOFT = "#2B1612"

    SKY = "#38BDF8"
    SKY_SOFT = "#0E2438"

    HOLD = "#F59E0B"
    HOLD_DEEP = "#D97706"
    HOLD_SOFT = "#2B200B"

    CUTAWAY = "#F43F5E"
    CUTAWAY_SOFT = "#2E121C"

    LANDED = "#10B981"
    LANDED_SOFT = "#0C2922"

    # Obsidian midnight-glass surfaces
    BG = "#07090F"
    SURFACE = "#0E131F"
    SURFACE_ELEV = "#151C2C"
    SURFACE_INPUT = "#0A0E17"
    SURFACE_HOVER = "#1C263B"

    # Crisp glass borders
    BORDER = "#1F2940"
    BORDER_STRONG = "#304063"

    # High-contrast typography inks
    INK = "#F4F7FC"
    INK2 = "#9CA9C4"
    INK3 = "#64748B"

    # Overlay
    OVERLAY_BG = "#0B101C"
    OVERLAY_BORDER = "#273552"


PLACEHOLDER_TEXT = "Ask SkyBlitz to do something..."
MODE_LABELS: tuple[tuple[str, str], ...] = (
    ("dry-run", "Dry-run"),
    ("background", "Background"),
    ("drive", "Drive"),
    ("guide", "Guide"),
)

_TASK_CHIP_COLORS: dict[str, tuple[str, str]] = {
    "Instant": (Palette.SKY, Palette.SKY_SOFT),
    "Queued": (Palette.HOLD, Palette.HOLD_SOFT),
    "Running": (Palette.CANOPY_HI, Palette.CANOPY_SOFT),
    "Done": (Palette.LANDED, Palette.LANDED_SOFT),
    "Error": (Palette.CUTAWAY, Palette.CUTAWAY_SOFT),
    "Cancelled": (Palette.INK3, Palette.SURFACE_ELEV),
}

_APP_SUPPLEMENT_QSS = f"""
/* Obsidian Midnight-Glass Base & Crisp Typography */
QWidget {{
    background-color: {Palette.BG};
    color: {Palette.INK};
    font-family: "Segoe UI Variable Text", "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
    selection-background-color: {Palette.CANOPY};
    selection-color: #FFFFFF;
}}
QMainWindow, QDialog {{
    background: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 #090D16,
        stop: 0.4 {Palette.BG},
        stop: 1 #05070C
    );
}}
QLabel {{
    background-color: transparent;
    color: {Palette.INK};
}}
QWidget#MoreDrawer,
QWidget[tabPage="true"],
QWidget[scrollContainer="true"],
QScrollArea > QWidget {{
    background-color: transparent;
}}

/* Elevated Cards & Midnight-Glass Containers */
QFrame#HeroCard {{
    background: qlineargradient(
        x1: 0, y1: 0, x2: 1, y2: 1,
        stop: 0 rgba(19, 27, 45, 245),
        stop: 0.55 rgba(14, 19, 31, 245),
        stop: 1 rgba(12, 18, 30, 245)
    );
    border: 1px solid {Palette.BORDER_STRONG};
    border-radius: 16px;
}}
QFrame#HeroDivider {{
    background-color: {Palette.BORDER};
    border: none;
    max-width: 1px;
    min-width: 1px;
}}
QFrame#TelemetryRibbon {{
    background-color: rgba(14, 19, 31, 215);
    border: 1px solid {Palette.BORDER};
    border-radius: 12px;
}}
QFrame#PromptCard {{
    background: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 rgba(22, 30, 48, 246),
        stop: 1 rgba(14, 19, 31, 246)
    );
    border: 1px solid {Palette.BORDER_STRONG};
    border-radius: 16px;
}}
QFrame#PromptCard:hover {{
    border: 1px solid rgba(56, 189, 248, 95);
}}
QFrame#PromptCard[focused="true"] {{
    border: 1px solid rgba(56, 189, 248, 175);
}}
QFrame#ControlDeck {{
    background-color: {Palette.SURFACE};
    border: 1px solid {Palette.BORDER};
    border-radius: 14px;
}}
QFrame#AnswerCard {{
    background-color: {Palette.SURFACE_ELEV};
    border: 1px solid {Palette.BORDER_STRONG};
    border-radius: 14px;
}}
QFrame#ConfirmCard {{
    background-color: {Palette.HOLD_SOFT};
    border: 1px solid {Palette.HOLD};
    border-radius: 13px;
}}
QFrame#ErrorCard {{
    background-color: {Palette.CUTAWAY_SOFT};
    border: 1px solid {Palette.CUTAWAY};
    border-radius: 13px;
}}
QFrame#TaskRowCard, QFrame#HistoryRowCard {{
    background-color: {Palette.SURFACE_INPUT};
    border: 1px solid {Palette.BORDER};
    border-radius: 11px;
}}
QFrame#TaskRowCard:hover, QFrame#HistoryRowCard:hover {{
    border: 1px solid {Palette.BORDER_STRONG};
    background-color: {Palette.SURFACE_ELEV};
}}
QFrame#BgStatsBanner {{
    background-color: {Palette.SURFACE_ELEV};
    border: 1px solid {Palette.BORDER};
    border-radius: 11px;
}}
QFrame#CursorPadCard {{
    background-color: {Palette.SURFACE};
    border: 1px solid {Palette.BORDER};
    border-radius: 13px;
}}

/* Inputs & Prompt Composer */
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox {{
    background-color: {Palette.SURFACE_INPUT};
    color: {Palette.INK};
    border: 1px solid {Palette.BORDER};
    border-radius: 10px;
    padding: 7px 11px;
    selection-background-color: {Palette.CANOPY};
    selection-color: #FFFFFF;
}}
QLineEdit:hover, QTextEdit:hover, QPlainTextEdit:hover {{
    border-color: {Palette.BORDER_STRONG};
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border: 1px solid {Palette.SKY};
    background-color: #0C1220;
}}
QLineEdit:disabled, QTextEdit:disabled {{
    color: {Palette.INK3};
    background-color: {Palette.BG};
}}
QPlainTextEdit#PromptEdit {{
    background-color: {Palette.SURFACE_INPUT};
    color: {Palette.INK};
    border: 1px solid {Palette.BORDER};
    border-radius: 11px;
    padding: 10px 13px;
    font-size: 13.5px;
}}
QPlainTextEdit#PromptEdit:hover {{
    border-color: {Palette.BORDER_STRONG};
}}
QPlainTextEdit#PromptEdit:focus {{
    border: 1px solid rgba(56, 189, 248, 130);
    background-color: #0B101B;
}}

/* ComboBox & CheckBox */
QComboBox {{
    background-color: {Palette.SURFACE_INPUT};
    color: {Palette.INK};
    border: 1px solid {Palette.BORDER};
    border-radius: 10px;
    padding: 6px 28px 6px 11px;
    min-height: 20px;
}}
QComboBox:hover {{
    border-color: {Palette.BORDER_STRONG};
}}
QComboBox:focus, QComboBox:on {{
    border-color: {Palette.SKY};
}}
QComboBox QAbstractItemView {{
    background-color: {Palette.SURFACE_ELEV};
    color: {Palette.INK};
    border: 1px solid {Palette.BORDER_STRONG};
    border-radius: 10px;
    padding: 4px;
    outline: none;
    selection-background-color: rgba(56, 189, 248, 56);
    selection-color: {Palette.INK};
}}
QCheckBox {{
    spacing: 8px;
    color: {Palette.INK};
    background-color: transparent;
}}
QCheckBox::indicator {{
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1px solid {Palette.BORDER_STRONG};
    background-color: {Palette.SURFACE_INPUT};
}}
QCheckBox::indicator:hover {{
    border-color: {Palette.CANOPY};
}}
QCheckBox::indicator:checked {{
    background-color: {Palette.CANOPY};
    border-color: {Palette.CANOPY_HI};
}}

/* Buttons */
QPushButton {{
    background-color: {Palette.SURFACE_ELEV};
    color: {Palette.INK};
    border: 1px solid {Palette.BORDER};
    border-radius: 10px;
    padding: 6px 13px;
    font-weight: 600;
}}
QPushButton:hover {{
    background-color: {Palette.SURFACE_HOVER};
    border-color: {Palette.BORDER_STRONG};
}}
QPushButton:pressed {{
    background-color: {Palette.SURFACE_INPUT};
}}
QPushButton:disabled {{
    background-color: {Palette.SURFACE};
    color: {Palette.INK3};
    border-color: {Palette.BORDER};
}}
QFrame#HeroCard QPushButton {{
    background-color: rgba(21, 28, 44, 170);
    color: {Palette.INK2};
    border: 1px solid {Palette.BORDER};
    border-radius: 9px;
    padding: 5px 10px;
    font-size: 11.5px;
    font-weight: 600;
}}
QFrame#HeroCard QPushButton:hover {{
    background-color: {Palette.SURFACE_HOVER};
    color: {Palette.INK};
    border-color: {Palette.BORDER_STRONG};
}}
QFrame#HeroCard QPushButton[active="true"] {{
    background-color: {Palette.SKY_SOFT};
    color: {Palette.SKY};
    border: 1px solid rgba(56, 189, 248, 95);
}}
QFrame#HeroCard QPushButton[heroPrimary="true"] {{
    background-color: {Palette.SURFACE_ELEV};
    color: {Palette.INK};
    border: 1px solid {Palette.BORDER_STRONG};
}}
QPushButton#RunBtn {{
    background-color: {Palette.CANOPY};
    color: #FFFFFF;
    border: 1px solid {Palette.CANOPY_HI};
    border-radius: 10px;
    padding: 7px 18px;
    font-weight: 700;
}}
QPushButton#RunBtn:hover {{
    background-color: {Palette.CANOPY_HI};
}}
QPushButton#RunBtn:pressed {{
    background-color: {Palette.CANOPY_DEEP};
}}
QPushButton#StopBtn, QPushButton#DangerBtn {{
    background-color: {Palette.CUTAWAY};
    color: #FFFFFF;
    border: none;
    border-radius: 10px;
    padding: 6px 14px;
    font-weight: 600;
}}
QPushButton#StopBtn:hover, QPushButton#DangerBtn:hover {{
    background-color: #FB617B;
}}
QPushButton#ApproveBtn {{
    background-color: {Palette.LANDED};
    color: #FFFFFF;
    border: none;
    border-radius: 10px;
    padding: 6px 14px;
    font-weight: 600;
}}
QPushButton#ApproveBtn:hover {{
    background-color: #34D399;
}}
QPushButton#MicBtn {{
    border-radius: 10px;
    padding: 6px 13px;
}}
QPushButton#MicBtn[active="true"] {{
    background-color: {Palette.SKY_SOFT};
    color: {Palette.SKY};
    border: 1px solid {Palette.SKY};
}}
QPushButton#SilentEndBtn {{
    background-color: {Palette.CUTAWAY_SOFT};
    color: {Palette.CUTAWAY};
    border: 1px solid {Palette.CUTAWAY};
    border-radius: 8px;
    padding: 4px 10px;
    font-size: 11px;
    font-weight: 700;
}}
QPushButton#SilentEndBtn:hover {{
    background-color: {Palette.CUTAWAY};
    color: #FFFFFF;
}}

/* Segmented Control & Mode Pills */
QFrame#ModeSegGroup {{
    background-color: {Palette.SURFACE_INPUT};
    border: 1px solid {Palette.BORDER};
    border-radius: 11px;
}}
QPushButton[modeSeg="true"] {{
    background-color: transparent;
    color: {Palette.INK2};
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 5px 13px;
    font-size: 12.5px;
    font-weight: 600;
}}
QPushButton[modeSeg="true"]:hover {{
    background-color: {Palette.SURFACE_HOVER};
    color: {Palette.INK};
}}
QPushButton[modeSeg="true"][selected="true"] {{
    background-color: {Palette.CANOPY};
    border: 1px solid {Palette.CANOPY_HI};
    color: #FFFFFF;
    font-weight: 700;
}}
QPushButton#TurboBtn, QPushButton#LiveBtn, QPushButton#VoiceBtn, QPushButton#CursorBtn, QPushButton#NonDisplayBtn {{
    border-radius: 11px;
    padding: 5px 13px;
    font-size: 12.5px;
}}
QPushButton#NonDisplayBtn[active="true"] {{
    background-color: {Palette.SKY_SOFT};
    color: {Palette.SKY};
    border: 1px solid {Palette.SKY};
    font-weight: 700;
}}
QPushButton#CursorBtn[active="true"] {{
    background-color: {Palette.LANDED_SOFT};
    color: {Palette.LANDED};
    border: 1px solid {Palette.LANDED};
    font-weight: 700;
}}
QPushButton[cursorPadBtn="true"] {{
    background-color: {Palette.SURFACE_ELEV};
    color: {Palette.INK};
    border: 1px solid {Palette.BORDER};
    border-radius: 9px;
    padding: 5px 11px;
    font-size: 11.5px;
    font-weight: 600;
}}
QPushButton[cursorPadBtn="true"]:hover {{
    background-color: {Palette.SURFACE_HOVER};
    border-color: {Palette.SKY};
}}
QPushButton#VoiceBtn[active="true"] {{
    background-color: {Palette.LANDED_SOFT};
    color: {Palette.LANDED};
    border: 1px solid {Palette.LANDED};
    font-weight: 700;
}}
QPushButton#TurboBtn[active="true"] {{
    background-color: {Palette.HOLD};
    color: #07090F;
    border: 1px solid {Palette.HOLD_DEEP};
    font-weight: 700;
}}
QPushButton#LiveBtn[active="true"] {{
    background-color: {Palette.SKY_SOFT};
    color: {Palette.SKY};
    border: 1px solid {Palette.SKY};
    font-weight: 700;
}}
QPushButton#DepBadgeBtn {{
    background-color: transparent;
    border: 1px solid {Palette.BORDER};
    border-radius: 8px;
    padding: 3px 10px;
    font-size: 11px;
}}
QPushButton#DepBadgeBtn:hover {{
    background-color: {Palette.SURFACE_HOVER};
}}

/* Clean Modern Pill Tabs */
QTabWidget::pane {{
    background-color: {Palette.SURFACE};
    border: 1px solid {Palette.BORDER};
    border-radius: 16px;
    top: 0px;
    padding: 6px;
}}
QTabBar {{
    background-color: transparent;
    qproperty-drawBase: 0;
}}
QTabBar::tab {{
    background-color: transparent;
    color: {Palette.INK2};
    border: 1px solid transparent;
    border-radius: 14px;
    padding: 6px 15px;
    margin-top: 2px;
    margin-right: 6px;
    margin-bottom: 8px;
    font-size: 12.5px;
    font-weight: 600;
}}
QTabBar::tab:hover:!selected {{
    color: {Palette.INK};
    background-color: {Palette.SURFACE_ELEV};
    border: 1px solid {Palette.BORDER};
}}
QTabBar::tab:selected {{
    background-color: {Palette.SKY_SOFT};
    color: {Palette.INK};
    border: 1px solid rgba(56, 189, 248, 128);
    font-weight: 700;
}}

/* ScrollAreas, ScrollBars, Tooltips & Menus */
QScrollArea {{
    background-color: transparent;
    border: none;
}}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
    background: {Palette.BORDER_STRONG};
    border-radius: 3px;
}}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{
    background: {Palette.INK3};
}}
QToolTip {{
    background-color: {Palette.SURFACE_ELEV};
    color: {Palette.INK};
    border: 1px solid {Palette.BORDER_STRONG};
    border-radius: 8px;
    padding: 5px 9px;
}}
QMenu {{
    background-color: {Palette.SURFACE_ELEV};
    color: {Palette.INK};
    border: 1px solid {Palette.BORDER_STRONG};
    border-radius: 10px;
    padding: 5px;
}}
QMenu::item:selected {{
    background-color: rgba(255, 98, 51, 56);
    color: {Palette.INK};
}}
"""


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


def _format_elapsed(ms: float) -> str:
    if ms < 1000.0:
        return f"{ms:.0f} ms"
    return f"{ms / 1000.0:.1f}s"


def _call_optional(obj: Any, names: tuple[str, ...], *args: Any, **kwargs: Any) -> Any:
    """Invoke the first callable method name present on ``obj``."""
    for name in names:
        fn = getattr(obj, name, None)
        if callable(fn):
            try:
                return fn(*args, **kwargs)
            except TypeError:
                if args:
                    return fn(*args)
                raise
    return None


def _match_fast(text: str) -> bool:
    try:
        return bool(match_fast_action(text))
    except Exception:
        return False


def _run_fast_action(text: str) -> dict[str, Any]:
    t0 = time.perf_counter()
    try:
        res = execute_fast_action(text)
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


def _pcm16_rms_level(pcm_bytes: bytes) -> float:
    """Compute normalized [0..1] RMS level from raw PCM16 audio bytes quickly."""
    if len(pcm_bytes) < 4:
        return 0.0
    try:
        even_len = len(pcm_bytes) & ~1
        view = memoryview(pcm_bytes[:even_len]).cast("h")
        step = max(1, len(view) // 64)
        samples = view[::step]
        if not samples:
            return 0.0
        acc = 0.0
        for s in samples:
            acc += float(s) * float(s)
        rms = math.sqrt(acc / len(samples))
        return min(1.0, rms / 9000.0)
    except Exception:
        return 0.0


class _PromptTextEdit(QPlainTextEdit):
    """Dark glass composer where Enter submits and Shift+Enter inserts a newline."""

    submitRequested = Signal()
    focusChanged = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PromptEdit")
        self.setPlaceholderText(PLACEHOLDER_TEXT)
        self.setTabChangesFocus(True)
        self.setFixedHeight(80)

    def focusInEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        super().focusInEvent(event)
        self.focusChanged.emit(True)

    def focusOutEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self.focusChanged.emit(False)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                super().keyPressEvent(event)
                return
            event.accept()
            self.submitRequested.emit()
            return
        super().keyPressEvent(event)


# --------------------------------------------------------------- Settings Dialog

class QtSettingsDialog(QDialog):
    """Tabbed Settings dialog with persistent bottom footer, DPAPI keys, and live test."""

    _connTestDone = Signal(bool, str, float)

    def __init__(
        self,
        parent: QWidget | None,
        settings: GuiSettings,
        key_store: KeyStore,
        brain: BrainProcess,
        on_save_and_restart: Callable[[GuiSettings], None],
        on_apply_behavior: Callable[[GuiSettings], None],
        initial_tab: int = 0,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("SkyBlitz Settings")
        self.resize(690, 580)
        self.setMinimumSize(600, 490)
        self.setModal(True)

        self._settings = settings.normalized()
        self._key_store = key_store
        self._brain = brain
        self._on_save_and_restart = on_save_and_restart
        self._on_apply_behavior = on_apply_behavior
        self._catalog = load_provider_catalog()
        self._provider_by_name = {p.display_name: p for p in self._catalog}
        self._show_key = False
        self._closing = False

        combined_qss = f"{QT_STYLESHEET}\n{_APP_SUPPLEMENT_QSS}".strip()
        self.setStyleSheet(combined_qss)

        self._connTestDone.connect(self._on_conn_test_done)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(16, 14, 16, 14)
        root_layout.setSpacing(12)

        self._tabs = QTabWidget(self)
        self._tabs.tabBar().setExpanding(False)
        self._tabs.tabBar().setCursor(Qt.CursorShape.PointingHandCursor)
        root_layout.addWidget(self._tabs, 1)

        self._build_provider_tab()
        self._build_behavior_tab()
        self._build_diagnostics_tab()

        if 0 <= initial_tab < self._tabs.count():
            self._tabs.setCurrentIndex(initial_tab)

        # Fixed bottom footer — ALWAYS visible regardless of tab height.
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 4, 0, 0)
        footer.setSpacing(10)
        path_hint = QLabel(f"Data: {gui_data_dir()}")
        path_hint.setStyleSheet(f"color: {Palette.INK3}; font-size: 11px;")
        footer.addWidget(path_hint, 1)

        save_btn = QPushButton("Save && Restart Brain")
        save_btn.setObjectName("RunBtn")
        save_btn.clicked.connect(self._save_and_restart)
        footer.addWidget(save_btn)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.reject)
        footer.addWidget(close_btn)
        root_layout.addLayout(footer)

        self._log_timer = QTimer(self)
        self._log_timer.setInterval(1000)
        self._log_timer.timeout.connect(self._render_logs)
        self._log_timer.start()

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        apply_dark_titlebar(self)

    def closeEvent(self, event: Any) -> None:
        self._closing = True
        self._log_timer.stop()
        super().closeEvent(event)

    def reject(self) -> None:
        self._closing = True
        self._log_timer.stop()
        super().reject()

    # ----------------------------------------------------------- Tab 1: Provider & Keys

    def _build_provider_tab(self) -> None:
        tab = QWidget()
        tab.setProperty("tabPage", True)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(10)

        current_info = get_provider_info(self._settings.provider, self._catalog)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        lbl_prov = QLabel("Model Provider")
        lbl_prov.setStyleSheet(f"color: {Palette.INK}; font-weight: 600;")
        grid.addWidget(lbl_prov, 0, 0)

        self._provider_combo = QComboBox()
        for p in self._catalog:
            self._provider_combo.addItem(p.display_name)
        self._provider_combo.setCurrentText(current_info.display_name)
        self._provider_combo.currentTextChanged.connect(self._on_provider_changed)
        grid.addWidget(self._provider_combo, 1, 0, 1, 2)

        self._provider_desc = QLabel(current_info.description)
        self._provider_desc.setStyleSheet(f"color: {Palette.INK2}; font-size: 11px;")
        self._provider_desc.setWordWrap(True)
        grid.addWidget(self._provider_desc, 1, 2)

        lbl_model = QLabel("Model")
        lbl_model.setStyleSheet(f"color: {Palette.INK}; font-weight: 600;")
        grid.addWidget(lbl_model, 2, 0)

        self._model_combo = QComboBox()
        self._model_combo.setEditable(True)
        self._model_combo.addItems(list(current_info.suggested_models))
        self._model_combo.setCurrentText(self._settings.model or current_info.default_model)
        grid.addWidget(self._model_combo, 3, 0, 1, 2)

        url_hdr = QHBoxLayout()
        url_hdr.setSpacing(10)
        lbl_url = QLabel("Base URL (optional override)")
        lbl_url.setStyleSheet(f"color: {Palette.INK}; font-weight: 600;")
        url_hdr.addWidget(lbl_url)
        url_hdr.addStretch(1)
        self._default_url_hint = QLabel("")
        self._default_url_hint.setStyleSheet(f"color: {Palette.INK3}; font-size: 11px;")
        url_hdr.addWidget(self._default_url_hint)
        grid.addLayout(url_hdr, 4, 0, 1, 2)

        self._base_url_edit = QLineEdit(self._settings.base_url or (current_info.default_base_url or ""))
        grid.addWidget(self._base_url_edit, 5, 0, 1, 2)

        self._test_conn_btn = QPushButton("Test Connection")
        self._test_conn_btn.clicked.connect(self._run_connection_test)
        grid.addWidget(self._test_conn_btn, 5, 2)

        self._conn_test_lbl = QLabel("")
        self._conn_test_lbl.setStyleSheet(f"color: {Palette.INK2}; font-size: 11px;")
        grid.addWidget(self._conn_test_lbl, 6, 0, 1, 3)

        # API Key row
        key_hdr = QHBoxLayout()
        self._key_title = QLabel("API Key")
        self._key_title.setStyleSheet(f"color: {Palette.INK}; font-weight: 600;")
        key_hdr.addWidget(self._key_title)
        self._key_status_lbl = QLabel("")
        self._key_status_lbl.setStyleSheet(f"color: {Palette.LANDED}; font-size: 11px; font-weight: 600;")
        key_hdr.addWidget(self._key_status_lbl, 0, Qt.AlignmentFlag.AlignRight)
        grid.addLayout(key_hdr, 7, 0, 1, 2)

        self._key_edit = QLineEdit()
        self._key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_edit.setPlaceholderText("Enter new API key (leave blank to keep stored DPAPI key)")
        grid.addWidget(self._key_edit, 8, 0, 1, 2)

        key_btns = QHBoxLayout()
        key_btns.setSpacing(6)
        self._toggle_key_btn = QPushButton("Show")
        self._toggle_key_btn.clicked.connect(self._toggle_show_key)
        key_btns.addWidget(self._toggle_key_btn)
        del_key_btn = QPushButton("Delete")
        del_key_btn.clicked.connect(self._delete_key)
        key_btns.addWidget(del_key_btn)
        grid.addLayout(key_btns, 8, 2)

        dpapi_note = (
            f"Keys are encrypted with Windows DPAPI (CryptProtectData) in {self._key_store.path.name} "
            "and injected only into the local brain subprocess."
            if self._key_store.supported
            else "DPAPI is unavailable on this OS — API keys will not be saved in plaintext."
        )
        note_lbl = QLabel(dpapi_note)
        note_lbl.setWordWrap(True)
        note_lbl.setStyleSheet(f"color: {Palette.INK3}; font-size: 11px;")
        grid.addWidget(note_lbl, 9, 0, 1, 3)

        # Voice / STT
        lbl_stt = QLabel("Voice / STT")
        lbl_stt.setStyleSheet(f"color: {Palette.INK}; font-weight: 600;")
        grid.addWidget(lbl_stt, 10, 0)

        self._stt_combo = QComboBox()
        self._stt_combo.setEditable(True)
        stt_choices = ["off", "openai", "deepgram", "whisper-local", "gemini:gemini-3.5-flash-lite"]
        if self._settings.stt_provider and self._settings.stt_provider not in stt_choices:
            stt_choices.append(self._settings.stt_provider)
        self._stt_combo.addItems(stt_choices)
        self._stt_combo.setCurrentText(self._settings.stt_provider or "off")
        grid.addWidget(self._stt_combo, 11, 0)

        self._stt_lang_edit = QLineEdit(self._settings.stt_language)
        self._stt_lang_edit.setPlaceholderText("auto")
        grid.addWidget(self._stt_lang_edit, 11, 1)

        lang_hint = QLabel("language (e.g. auto, en)")
        lang_hint.setStyleSheet(f"color: {Palette.INK3}; font-size: 11px;")
        grid.addWidget(lang_hint, 11, 2)

        # Host & Port
        net_row = QHBoxLayout()
        net_row.setSpacing(8)
        net_lbl = QLabel("Brain Host:")
        net_lbl.setStyleSheet(f"color: {Palette.INK2}; font-size: 12px;")
        net_row.addWidget(net_lbl)
        self._host_edit = QLineEdit(self._settings.host)
        self._host_edit.setMaximumWidth(160)
        net_row.addWidget(self._host_edit)
        port_lbl = QLabel("Port:")
        port_lbl.setStyleSheet(f"color: {Palette.INK2}; font-size: 12px;")
        net_row.addWidget(port_lbl)
        self._port_edit = QLineEdit(str(self._settings.port))
        self._port_edit.setMaximumWidth(84)
        net_row.addWidget(self._port_edit)
        net_row.addStretch(1)
        grid.addLayout(net_row, 12, 0, 1, 3)

        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 2)
        layout.addLayout(grid)
        layout.addStretch(1)

        self._sync_provider_ui(current_info)
        self._tabs.addTab(tab, "Provider && Keys")

    def _on_provider_changed(self, name: str) -> None:
        info = self._provider_by_name.get(name) or self._catalog[0]
        self._model_combo.blockSignals(True)
        self._model_combo.clear()
        self._model_combo.addItems(list(info.suggested_models))
        self._model_combo.setCurrentText(info.default_model)
        self._model_combo.blockSignals(False)
        self._base_url_edit.setText(info.default_base_url or "")
        self._key_edit.setText("")
        self._conn_test_lbl.setText("")
        self._sync_provider_ui(info)

    def _sync_provider_ui(self, info: Any) -> None:
        self._provider_desc.setText(info.description)
        if info.vendor != "fake":
            self._base_url_edit.setEnabled(True)
            self._default_url_hint.setText(f"default: {info.default_base_url}" if info.default_base_url else "")
        else:
            self._base_url_edit.setEnabled(False)
            self._default_url_hint.setText("offline")
        if not info.key_env:
            self._key_title.setText("API Key (not required)")
            self._key_status_lbl.setText("No key needed")
            self._key_status_lbl.setStyleSheet(f"color: {Palette.INK3}; font-size: 11px;")
            self._key_edit.setEnabled(False)
        else:
            self._key_title.setText(f"API Key ({info.key_env})")
            self._key_edit.setEnabled(True)
            if self._key_store.has_key(info.key_env):
                self._key_status_lbl.setText("Saved (DPAPI encrypted)")
                self._key_status_lbl.setStyleSheet(f"color: {Palette.LANDED}; font-size: 11px; font-weight: 600;")
            elif info.needs_key:
                self._key_status_lbl.setText("Not set")
                self._key_status_lbl.setStyleSheet(f"color: {Palette.HOLD}; font-size: 11px; font-weight: 600;")
            else:
                self._key_status_lbl.setText("Optional")
                self._key_status_lbl.setStyleSheet(f"color: {Palette.INK3}; font-size: 11px;")

    def _run_connection_test(self) -> None:
        info = self._provider_by_name.get(self._provider_combo.currentText()) or self._catalog[0]
        model = self._model_combo.currentText().strip() or info.default_model
        base_url = self._base_url_edit.text().strip()
        api_key = self._key_edit.text().strip()
        if not api_key and info.key_env:
            api_key = self._key_store.get_key(info.key_env) or ""

        self._test_conn_btn.setEnabled(False)
        self._conn_test_lbl.setText(f"Testing {info.display_name}…")
        self._conn_test_lbl.setStyleSheet(f"color: {Palette.SKY}; font-size: 11px;")

        def _worker() -> None:
            ok, msg, ms = test_provider_connection(
                info.id,
                model=model,
                base_url=base_url,
                api_key=api_key or None,
                timeout=6.0,
            )
            if not self._closing:
                self._connTestDone.emit(ok, msg, float(ms))

        threading.Thread(target=_worker, name="freefall-qt-conn-test", daemon=True).start()

    def _on_conn_test_done(self, ok: bool, msg: str, ms: float) -> None:
        if self._closing:
            return
        self._test_conn_btn.setEnabled(True)
        if ok:
            detail = msg.removeprefix("OK").strip(" —·:-()")
            text = f"OK · {ms:.0f} ms" + (f" · {detail}" if detail else "")
            self._conn_test_lbl.setText(text)
            self._conn_test_lbl.setStyleSheet(f"color: {Palette.LANDED}; font-size: 11px; font-weight: 600;")
        else:
            suffix = f" ({ms:.0f} ms)" if ms > 0 else ""
            self._conn_test_lbl.setText(f"{msg}{suffix}")
            self._conn_test_lbl.setStyleSheet(f"color: {Palette.CUTAWAY}; font-size: 11px;")

    def _toggle_show_key(self) -> None:
        self._show_key = not self._show_key
        self._key_edit.setEchoMode(QLineEdit.EchoMode.Normal if self._show_key else QLineEdit.EchoMode.Password)
        self._toggle_key_btn.setText("Hide" if self._show_key else "Show")

    def _delete_key(self) -> None:
        info = self._provider_by_name.get(self._provider_combo.currentText())
        if not info or not info.key_env:
            return
        self._key_store.delete_key(info.key_env)
        self._key_edit.setText("")
        self._sync_provider_ui(info)

    # ----------------------------------------------------------- Tab 2: Behavior & Overlay

    def _build_behavior_tab(self) -> None:
        tab = QWidget()
        tab.setProperty("tabPage", True)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(10)

        mode_row = QHBoxLayout()
        lbl_mode = QLabel("Default Mode")
        lbl_mode.setStyleSheet(f"color: {Palette.INK}; font-weight: 600;")
        mode_row.addWidget(lbl_mode)
        self._mode_combo = QComboBox()
        self._mode_combo.addItems(list(VALID_MODES))
        self._mode_combo.setCurrentText(self._settings.mode)
        self._mode_combo.currentTextChanged.connect(lambda _t: self._apply_behavior_now())
        mode_row.addWidget(self._mode_combo)
        mode_row.addStretch(1)
        layout.addLayout(mode_row)

        self._turbo_chk = QCheckBox(
            "⚡ Turbo mode (auto-approve normal actions in <1 ms; hard safety DENY rules stay active)"
        )
        self._confirm_risky_chk = QCheckBox("Confirm risky actions before executing")
        self._overlay_chk = QCheckBox("Show floating Drop overlay pill on desktop (Overlay ON/OFF)")
        self._exclude_cap_chk = QCheckBox("Hide SkyBlitz windows from screen capture (WDA_EXCLUDEFROMCAPTURE)")
        self._live_chk = QCheckBox("Enable Live streaming mode by default")
        self._speak_chk = QCheckBox("🔊 Speak agent replies aloud (real Gemini Live voice + Windows TTS)")
        self._auto_start_chk = QCheckBox("Automatically start local SkyBlitz brain on launch")
        self._hotkey_chk = QCheckBox("Enable global toggle hotkey")

        checks = (
            (self._turbo_chk, self._settings.turbo_mode),
            (self._confirm_risky_chk, self._settings.confirm_risky),
            (self._overlay_chk, self._settings.overlay_enabled),
            (self._exclude_cap_chk, self._settings.exclude_from_capture),
            (self._live_chk, self._settings.live_enabled),
            (self._speak_chk, self._settings.speak_replies),
            (self._auto_start_chk, self._settings.auto_start_brain),
            (self._hotkey_chk, self._settings.hotkey_enabled),
        )
        for chk, initial in checks:
            chk.setChecked(bool(initial))
            chk.toggled.connect(lambda _checked: self._apply_behavior_now())
            layout.addWidget(chk)

        hk_row = QHBoxLayout()
        hk_lbl = QLabel("Global Hotkey Combo:")
        hk_lbl.setStyleSheet(f"color: {Palette.INK2}; font-size: 12px;")
        hk_row.addWidget(hk_lbl)
        self._hotkey_combo = QComboBox()
        self._hotkey_combo.setEditable(True)
        combos = ["Alt+Space", "Ctrl+Shift+Space"]
        if self._settings.hotkey_combo and self._settings.hotkey_combo not in combos:
            combos.insert(0, self._settings.hotkey_combo)
        self._hotkey_combo.addItems(combos)
        self._hotkey_combo.setCurrentText(self._settings.hotkey_combo or "Alt+Space")
        hk_row.addWidget(self._hotkey_combo)
        hk_row.addStretch(1)
        layout.addLayout(hk_row)

        layout.addStretch(1)
        self._tabs.addTab(tab, "Behavior && Overlay")

    def _collect_settings(self) -> GuiSettings:
        info = self._provider_by_name.get(self._provider_combo.currentText()) or self._catalog[0]
        try:
            port = int(self._port_edit.text().strip())
        except ValueError:
            port = self._settings.port
        return GuiSettings(
            provider=info.id,
            model=self._model_combo.currentText().strip() or info.default_model,
            mode=self._mode_combo.currentText(),
            host=self._host_edit.text().strip() or "127.0.0.1",
            port=port,
            live_enabled=self._live_chk.isChecked(),
            overlay_enabled=self._overlay_chk.isChecked(),
            exclude_from_capture=self._exclude_cap_chk.isChecked(),
            confirm_risky=self._confirm_risky_chk.isChecked(),
            turbo_mode=self._turbo_chk.isChecked(),
            base_url=self._base_url_edit.text().strip(),
            stt_provider=self._stt_combo.currentText().strip() or "off",
            stt_language=self._stt_lang_edit.text().strip() or "auto",
            speak_replies=self._speak_chk.isChecked(),
            auto_start_brain=self._auto_start_chk.isChecked(),
            hotkey_enabled=self._hotkey_chk.isChecked(),
            hotkey_combo=self._hotkey_combo.currentText().strip() or "Alt+Space",
        ).normalized()

    def _apply_behavior_now(self) -> None:
        self._settings = self._collect_settings()
        save_settings(self._settings)
        self._on_apply_behavior(self._settings)

    def _save_and_restart(self) -> None:
        info = self._provider_by_name.get(self._provider_combo.currentText()) or self._catalog[0]
        new_key = self._key_edit.text().strip()
        if new_key and info.key_env:
            try:
                self._key_store.set_key(info.key_env, new_key)
                self._key_edit.setText("")
            except KeyStorageError as exc:
                QMessageBox.critical(self, "Key Storage Error", str(exc))
                return
        new_settings = self._collect_settings()
        save_settings(new_settings)
        self._settings = new_settings
        self._sync_provider_ui(info)
        self._on_save_and_restart(new_settings)
        self._closing = True
        self._log_timer.stop()
        self.accept()

    # ----------------------------------------------------------- Tab 3: Diagnostics & Logs

    def _build_diagnostics_tab(self) -> None:
        tab = QWidget()
        tab.setProperty("tabPage", True)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        dep_hdr = QHBoxLayout()
        lbl_py = QLabel(f"Python {sys.version.split()[0]} · Dependencies")
        lbl_py.setStyleSheet(f"color: {Palette.INK}; font-weight: 600;")
        dep_hdr.addWidget(lbl_py)
        dep_hdr.addStretch(1)

        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self._refresh_deps)
        dep_hdr.addWidget(refresh_btn)

        copy_btn = QPushButton("Copy Report")
        copy_btn.clicked.connect(self._copy_report)
        dep_hdr.addWidget(copy_btn)
        layout.addLayout(dep_hdr)

        self._dep_list = QListWidget()
        self._dep_list.setMaximumHeight(168)
        self._dep_list.setStyleSheet(
            f"QListWidget {{ background: {Palette.SURFACE_INPUT}; border: 1px solid {Palette.BORDER}; "
            "border-radius: 10px; padding: 4px; }"
        )
        layout.addWidget(self._dep_list)
        self._refresh_deps()

        log_hdr = QHBoxLayout()
        lbl_logs = QLabel("Local Brain Logs (stdout / stderr)")
        lbl_logs.setStyleSheet(f"color: {Palette.INK}; font-weight: 600;")
        log_hdr.addWidget(lbl_logs)
        log_hdr.addStretch(1)
        clear_logs_btn = QPushButton("Clear")
        clear_logs_btn.clicked.connect(lambda: (self._brain.clear_logs(), self._render_logs()))
        log_hdr.addWidget(clear_logs_btn)
        layout.addLayout(log_hdr)

        self._log_view = QPlainTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setFont(QFont("Cascadia Mono", 9))
        self._log_view.setStyleSheet(
            f"background: {Palette.SURFACE_INPUT}; color: {Palette.INK2}; border: 1px solid {Palette.BORDER}; "
            "border-radius: 10px;"
        )
        layout.addWidget(self._log_view, 1)
        self._render_logs()

        self._tabs.addTab(tab, "Diagnostics && Logs")

    def _refresh_deps(self) -> None:
        self._dep_list.clear()
        deps = probe_dependencies()
        for name, (ok, detail) in deps.items():
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(6, 2, 6, 2)
            rl.setSpacing(8)
            pkg_lbl = QLabel(name)
            pkg_lbl.setFixedWidth(96)
            pkg_lbl.setStyleSheet(f"color: {Palette.INK}; font-weight: 600; font-size: 12px;")
            rl.addWidget(pkg_lbl)

            badge = QLabel("READY" if ok else "MISSING")
            badge.setFixedWidth(72)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            fg = Palette.LANDED if ok else Palette.HOLD
            bg = Palette.LANDED_SOFT if ok else Palette.HOLD_SOFT
            badge.setStyleSheet(
                f"background: {bg}; color: {fg}; border-radius: 6px; padding: 2px 6px; "
                "font-size: 10px; font-weight: 700;"
            )
            rl.addWidget(badge)

            det_lbl = QLabel(detail)
            det_lbl.setStyleSheet(f"color: {Palette.INK2}; font-size: 11px;")
            rl.addWidget(det_lbl, 1)

            item = QListWidgetItem(self._dep_list)
            item.setSizeHint(QSize(0, 26))
            self._dep_list.setItemWidget(item, row)

    def _render_logs(self) -> None:
        if self._closing:
            return
        lines = self._brain.recent_logs()
        text = "\n".join(lines) if lines else "(no brain output yet)"
        if self._log_view.toPlainText() != text:
            self._log_view.setPlainText(text)
            sb = self._log_view.verticalScrollBar()
            sb.setValue(sb.maximum())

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
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(redact(report))
        QMessageBox.information(self, "Copied", "Diagnostics report copied to clipboard (keys scrubbed).")


# --------------------------------------------------------------- Main Application

class QtFreefallApp(QMainWindow):
    """60 FPS animated PySide6 SkyBlitz Windows Desktop Application."""

    _hotkeyTriggered = Signal()

    def __init__(
        self,
        *,
        auto_start_brain: bool | None = None,
        settings: GuiSettings | None = None,
        parent: QWidget | None = None,
    ) -> None:
        if QApplication.instance() is None:
            try:
                enable_dpi_awareness()
            except Exception:
                pass
        super().__init__(parent)

        self.setWindowTitle("SkyBlitz")
        self.setWindowIcon(create_app_icon())
        self.resize(830, 740)
        self.setMinimumSize(720, 590)

        combined_qss = f"{QT_STYLESHEET}\n{_APP_SUPPLEMENT_QSS}".strip()
        self.setStyleSheet(combined_qss)

        self.settings = (settings or load_settings()).normalized()
        self._auto_start_override = auto_start_brain
        self._pre_turbo_confirm_risky = True if self.settings.turbo_mode else self.settings.confirm_risky

        self.key_store = KeyStore()
        self.history: list[HistoryEntry] = load_history()

        self._events: "queue.Queue[GuiEvent]" = queue.Queue()
        self._state = "offline"
        self._task_start_ts: float | None = None
        self._active_task_text: str = ""
        self._last_task_text: str = ""
        self._last_error_text: str = ""
        self._last_answer_text: str = ""
        self._steps: list[tuple[str, str, str]] = []  # (stamp, kind, text)
        self._last_latency_ms: float | None = None
        self._pending_confirm: tuple[str, str] | None = None
        self._saved_target_hwnd: int | None = None
        self._closing = False
        self._mic_level = 0.0
        self._live_fast_recent: dict[str, float] = {}
        self._win32_applied = False

        # Multi-task queue & instant fast-path worker pool
        self._task_pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="freefall-qt-fast"
        )
        self._tasks: list[_TaskItem] = []
        self._llm_queue: "collections.deque[_TaskItem]" = collections.deque()
        self._active_llm_task: _TaskItem | None = None
        self._task_seq = 0
        self._task_row_clocks: dict[str, QLabel] = {}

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
            confirm_risky=False if self.settings.turbo_mode else self.settings.confirm_risky,
            speak_replies=self.settings.speak_replies,
        )
        from .fast_actions import set_gui_window_context

        self.tts = WindowsTTS()
        self.tts.set_enabled(self.settings.speak_replies)
        self.screen_capture = OptionalScreenCapture(on_frame=self.ws.send_frame, fps=3.5)

        def _own_hwnds() -> tuple[int, ...]:
            try:
                return (int(self.winId()),)
            except Exception:
                return ()

        set_gui_window_context(own_hwnds_fn=_own_hwnds, target_hwnd_fn=lambda: self._saved_target_hwnd)
        self.ws.set_window_context(own_hwnds_fn=_own_hwnds, target_hwnd_fn=lambda: self._saved_target_hwnd)
        self.mic_capture = OptionalMicCapture(
            on_chunk=self._on_mic_chunk,
            on_error=lambda msg: self._events.put(GuiEvent("mic.error", {"message": msg})),
        )
        self._hotkeyTriggered.connect(self.toggle_window_visibility)
        self.hotkey = GlobalHotkey(
            on_trigger=self._hotkeyTriggered.emit,
            combo=self.settings.hotkey_combo,
        )

        # Independent SkyBlitz Cursor & Headless Non-Display Manager
        self.cursor = get_cursor()
        self._cursor_pad_visible = False
        self._cursor_unsub: Callable[[], None] | None = None
        self.non_display = get_non_display_manager()
        self._non_display_unsub: Callable[[], None] | None = None
        self._bg_snapshot: BackgroundSnapshot | None = None

        # Build UI & floating overlay & tray icon
        self._build_ui()
        self.overlay = self._create_overlay()
        self._cursor_unsub = self.cursor.subscribe(self._on_cursor_event)
        self._non_display_unsub = self.non_display.subscribe(self._on_non_display_event)
        self._setup_tray()

        if self.settings.overlay_enabled:
            _call_optional(self.overlay, ("set_visible",), True)
        if self.settings.hotkey_enabled:
            self.hotkey.start()

        # 60 FPS animation + event loop timer (16 ms)
        self._frame_timer = QTimer(self)
        self._frame_timer.setInterval(16)
        self._frame_timer.timeout.connect(self._on_frame_tick)
        self._frame_timer.start()

        should_auto_start = (
            self.settings.auto_start_brain
            if self._auto_start_override is None
            else bool(self._auto_start_override)
        )
        if should_auto_start:
            self.warm_provider_async()
            self.start_brain_async()
        else:
            self._set_state("offline", "Paused (click Settings)")

    def _create_overlay(self) -> QtWindowsOverlay:
        return QtWindowsOverlay(
            on_stop=self._stop_task,
            on_confirm=self._respond_confirm,
            exclude_from_capture=self.settings.exclude_from_capture,
            on_start=self._toggle_mic,
            on_end_app=self.end_application,
            on_hide_overlay=self._toggle_overlay,
        )

    # ----------------------------------------------------------- UI Construction

    @staticmethod
    def _set_style_prop(widget: QWidget, name: str, value: Any) -> None:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.setSpacing(11)

        # 1. Obsidian Midnight-Glass Hero Header Card
        hero = QFrame()
        hero.setObjectName("HeroCard")
        hero_lay = QHBoxLayout(hero)
        hero_lay.setContentsMargins(16, 12, 16, 12)
        hero_lay.setSpacing(12)

        self._drop_widget = AnimatedDropWidget(54)
        hero_lay.addWidget(self._drop_widget)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)

        title_lbl = QLabel("SkyBlitz™")
        title_lbl.setStyleSheet(
            f"color: {Palette.INK}; font-size: 19px; font-weight: 700; letter-spacing: -0.3px;"
        )
        title_col.addWidget(title_lbl)

        tagline_lbl = QLabel("Multi-Language AI Desktop Agent")
        tagline_lbl.setStyleSheet(
            f"color: {Palette.SKY}; font-size: 11px; font-weight: 600; letter-spacing: 0.1px;"
        )
        title_col.addWidget(tagline_lbl)

        self._subtitle_lbl = QLabel("Multi-Language AI Desktop Agent")
        self._subtitle_lbl.setStyleSheet(f"color: {Palette.INK3}; font-size: 11px;")
        title_col.addWidget(self._subtitle_lbl)
        hero_lay.addLayout(title_col, 1)

        self._waveform = VoiceWaveformWidget(width=104, height=28)
        hero_lay.addWidget(self._waveform)

        self._status_pill = StatusPillWidget()
        hero_lay.addWidget(self._status_pill)

        hero_div = QFrame()
        hero_div.setObjectName("HeroDivider")
        hero_div.setFixedHeight(22)
        hero_lay.addWidget(hero_div)

        self._overlay_btn = QPushButton("Overlay: ON" if self.settings.overlay_enabled else "Overlay: OFF")
        self._overlay_btn.setProperty("active", bool(self.settings.overlay_enabled))
        self._overlay_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._overlay_btn.clicked.connect(self._toggle_overlay)
        hero_lay.addWidget(self._overlay_btn)

        self._tray_btn = QPushButton("Tray")
        self._tray_btn.setToolTip("Hide SkyBlitz to System Tray")
        self._tray_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._tray_btn.clicked.connect(self.hide_to_tray)
        hero_lay.addWidget(self._tray_btn)

        settings_btn = QPushButton("Settings")
        settings_btn.setProperty("heroPrimary", True)
        settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        settings_btn.clicked.connect(lambda: self.open_settings(0))
        hero_lay.addWidget(settings_btn)

        outer.addWidget(hero)

        # 2. Provider & Telemetry Ribbon
        ribbon = QFrame()
        ribbon.setObjectName("TelemetryRibbon")
        rib_lay = QHBoxLayout(ribbon)
        rib_lay.setContentsMargins(14, 7, 14, 7)
        rib_lay.setSpacing(8)

        self._model_chip = QLabel("")
        self._model_chip.setFont(QFont("Cascadia Mono", 9))
        self._model_chip.setStyleSheet(
            f"background: {Palette.SURFACE_INPUT}; color: {Palette.INK}; "
            f"border: 1px solid {Palette.BORDER}; border-radius: 8px; padding: 3px 10px;"
        )
        rib_lay.addWidget(self._model_chip)

        self._security_chip = QLabel("")
        rib_lay.addWidget(self._security_chip)

        self._egress_chip = QLabel("")
        rib_lay.addWidget(self._egress_chip)

        rib_lay.addStretch(1)

        self._latency_lbl = QLabel("— ms")
        self._latency_lbl.setFont(QFont("Cascadia Mono", 9))
        self._latency_lbl.setStyleSheet(f"color: {Palette.INK2};")
        rib_lay.addWidget(self._latency_lbl)

        self._deps_btn = QPushButton("7/7 Ready")
        self._deps_btn.setObjectName("DepBadgeBtn")
        self._deps_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._deps_btn.clicked.connect(lambda: self.open_settings(2))
        rib_lay.addWidget(self._deps_btn)

        outer.addWidget(ribbon)
        self._refresh_provider_bar()

        # 3. Modern Elevated Prompt Composer
        prompt_card = QFrame()
        prompt_card.setObjectName("PromptCard")
        prompt_card.setProperty("focused", False)
        pc_lay = QVBoxLayout(prompt_card)
        pc_lay.setContentsMargins(14, 12, 14, 12)
        pc_lay.setSpacing(9)

        self._prompt_edit = _PromptTextEdit()
        self._prompt_edit.submitRequested.connect(self._submit_prompt)
        self._prompt_edit.focusChanged.connect(
            lambda focused, card=prompt_card: self._set_style_prop(card, "focused", focused)
        )
        pc_lay.addWidget(self._prompt_edit)

        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        hint_lbl = QLabel("Enter to run · Shift+Enter newline · ; or multi-line for batch")
        hint_lbl.setStyleSheet(f"color: {Palette.INK3}; font-size: 11px;")
        action_row.addWidget(hint_lbl)
        action_row.addStretch(1)

        self._mic_btn = QPushButton("Mic")
        self._mic_btn.setObjectName("MicBtn")
        self._mic_btn.setProperty("active", False)
        self._mic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mic_btn.clicked.connect(self._toggle_mic)
        action_row.addWidget(self._mic_btn)

        self._stop_btn = QPushButton("Stop")
        self._stop_btn.setObjectName("StopBtn")
        self._stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._stop_btn.clicked.connect(self._stop_task)
        action_row.addWidget(self._stop_btn)

        self._run_btn = QPushButton("⚡ Run")
        self._run_btn.setObjectName("RunBtn")
        self._run_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        glow = QGraphicsDropShadowEffect(self._run_btn)
        glow.setBlurRadius(20)
        glow.setOffset(0, 2)
        glow.setColor(QColor(255, 98, 51, 135))
        self._run_btn.setGraphicsEffect(glow)
        self._run_btn.clicked.connect(self._submit_prompt)
        action_row.addWidget(self._run_btn)

        pc_lay.addLayout(action_row)
        outer.addWidget(prompt_card)

        # 4. Simplified Control Deck (essentials visible, secondary options tucked under More ▾)
        deck = QFrame()
        deck.setObjectName("ControlDeck")
        deck_lay = QVBoxLayout(deck)
        deck_lay.setContentsMargins(12, 9, 12, 9)
        deck_lay.setSpacing(8)

        mode_top = QHBoxLayout()
        mode_top.setSpacing(8)

        seg_group = QFrame()
        seg_group.setObjectName("ModeSegGroup")
        seg_lay = QHBoxLayout(seg_group)
        seg_lay.setContentsMargins(3, 3, 3, 3)
        seg_lay.setSpacing(3)

        self._mode_buttons: dict[str, QPushButton] = {}
        for mode_key, mode_label in MODE_LABELS:
            btn = QPushButton(mode_label)
            btn.setProperty("modeSeg", True)
            btn.setProperty("selected", False)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _chk=False, m=mode_key: self._select_mode(m))
            seg_lay.addWidget(btn)
            self._mode_buttons[mode_key] = btn

        mode_top.addWidget(seg_group)
        mode_top.addStretch(1)

        self._turbo_btn = QPushButton("⚡ Turbo: OFF")
        self._turbo_btn.setObjectName("TurboBtn")
        self._turbo_btn.setProperty("active", False)
        self._turbo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._turbo_btn.clicked.connect(self._toggle_turbo)
        mode_top.addWidget(self._turbo_btn)

        self._live_btn = QPushButton("● Live: OFF")
        self._live_btn.setObjectName("LiveBtn")
        self._live_btn.setProperty("active", False)
        self._live_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._live_btn.clicked.connect(self._toggle_live)
        mode_top.addWidget(self._live_btn)

        self._more_btn = QPushButton("More ▾")
        self._more_btn.setProperty("cursorPadBtn", True)
        self._more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._more_btn.clicked.connect(self._toggle_more_drawer)
        mode_top.addWidget(self._more_btn)
        deck_lay.addLayout(mode_top)

        self._more_drawer = QWidget()
        self._more_drawer.setObjectName("MoreDrawer")
        self._more_drawer.setVisible(False)
        mode_row = QHBoxLayout(self._more_drawer)
        mode_row.setContentsMargins(2, 4, 2, 0)
        mode_row.setSpacing(8)

        self._voice_btn = QPushButton("🔊 Voice: ON")
        self._voice_btn.setObjectName("VoiceBtn")
        self._voice_btn.setProperty("active", True)
        self._voice_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._voice_btn.clicked.connect(self._toggle_voice)
        mode_row.addWidget(self._voice_btn)

        self._cursor_btn = QPushButton("🎯 Cursor: OFF")
        self._cursor_btn.setObjectName("CursorBtn")
        self._cursor_btn.setProperty("active", False)
        self._cursor_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cursor_btn.clicked.connect(self._toggle_cursor_pad)
        mode_row.addWidget(self._cursor_btn)

        self._non_display_btn = QPushButton("🫥 Non-Display: OFF")
        self._non_display_btn.setObjectName("NonDisplayBtn")
        self._non_display_btn.setProperty("active", False)
        self._non_display_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._non_display_btn.clicked.connect(self._toggle_non_display)
        mode_row.addWidget(self._non_display_btn)

        self._analyze_btn = QPushButton("📁 Analyze Folder")
        self._analyze_btn.setProperty("cursorPadBtn", True)
        self._analyze_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._analyze_btn.clicked.connect(self._prompt_analyze_folder)
        mode_row.addWidget(self._analyze_btn)
        mode_row.addStretch(1)

        deck_lay.addWidget(self._more_drawer)
        outer.addWidget(deck)
        self._refresh_mode_bar()

        # 5. Inline Animated Confirmation Card (collapsed until confirm/drive arrives)
        self._confirm_card = QFrame()
        self._confirm_card.setObjectName("ConfirmCard")
        self._confirm_card.setMaximumHeight(0)
        self._confirm_card.setVisible(False)
        cf_lay = QVBoxLayout(self._confirm_card)
        cf_lay.setContentsMargins(14, 10, 14, 10)
        cf_lay.setSpacing(6)

        self._confirm_title = QLabel("Action requires approval")
        self._confirm_title.setStyleSheet(f"color: {Palette.HOLD}; font-weight: 700; font-size: 12px;")
        cf_lay.addWidget(self._confirm_title)

        self._confirm_summary = QLabel("")
        self._confirm_summary.setWordWrap(True)
        self._confirm_summary.setStyleSheet(f"color: {Palette.INK}; font-size: 13px;")
        cf_lay.addWidget(self._confirm_summary)

        cf_btns = QHBoxLayout()
        cf_btns.setSpacing(8)
        approve_btn = QPushButton("Approve")
        approve_btn.setObjectName("ApproveBtn")
        approve_btn.clicked.connect(lambda: self._respond_confirm(True))
        cf_btns.addWidget(approve_btn)
        deny_btn = QPushButton("Deny")
        deny_btn.setObjectName("DangerBtn")
        deny_btn.clicked.connect(lambda: self._respond_confirm(False))
        cf_btns.addWidget(deny_btn)
        cf_btns.addStretch(1)
        cf_lay.addLayout(cf_btns)

        self._confirm_anim = QPropertyAnimation(self._confirm_card, b"maximumHeight", self)
        self._confirm_anim.setDuration(180)
        self._confirm_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._confirm_anim.finished.connect(self._on_confirm_anim_finished)
        outer.addWidget(self._confirm_card)

        # 5b. Collapsible Independent SkyBlitz Cursor Control Pad
        self._cursor_pad = self._build_cursor_pad()
        self._cursor_pad.setVisible(False)
        outer.addWidget(self._cursor_pad)

        # 6. Tabbed Workspace: Now & Queue | Live Feed | History | BG Manager | Skills
        self._tabs = QTabWidget()
        self._tabs.tabBar().setExpanding(False)
        self._tabs.tabBar().setCursor(Qt.CursorShape.PointingHandCursor)
        outer.addWidget(self._tabs, 1)

        self._build_now_tab()
        self._build_feed_tab()
        self._build_history_tab()
        self._build_bg_manager_tab()
        self._build_skills_tab()

    def _build_now_tab(self) -> None:
        tab = QWidget()
        tab.setProperty("tabPage", True)
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        # Active task header + live 0.0s timer
        top = QHBoxLayout()
        self._now_task_lbl = QLabel("No active task")
        self._now_task_lbl.setStyleSheet(f"color: {Palette.INK}; font-size: 14px; font-weight: 700;")
        top.addWidget(self._now_task_lbl, 1)
        self._elapsed_lbl = QLabel("0.0s")
        self._elapsed_lbl.setFont(QFont("Cascadia Mono", 10))
        self._elapsed_lbl.setStyleSheet(f"color: {Palette.INK2};")
        top.addWidget(self._elapsed_lbl)
        lay.addLayout(top)

        # Queue header
        q_hdr = QHBoxLayout()
        q_title = QLabel("Tasks & Queue")
        q_title.setStyleSheet(f"color: {Palette.INK2}; font-size: 12px; font-weight: 600;")
        q_hdr.addWidget(q_title)
        self._queue_count_lbl = QLabel("0 tasks")
        self._queue_count_lbl.setStyleSheet(f"color: {Palette.INK3}; font-size: 11px;")
        q_hdr.addWidget(self._queue_count_lbl)
        q_hdr.addStretch(1)
        clear_done_btn = QPushButton("Clear Done")
        clear_done_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_done_btn.clicked.connect(self._clear_finished_tasks)
        q_hdr.addWidget(clear_done_btn)
        lay.addLayout(q_hdr)

        # Multi-Task Queue ScrollArea
        self._queue_scroll = QScrollArea()
        self._queue_scroll.setWidgetResizable(True)
        self._queue_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._queue_scroll.setMinimumHeight(130)
        self._queue_container = QWidget()
        self._queue_container.setProperty("scrollContainer", True)
        self._queue_layout = QVBoxLayout(self._queue_container)
        self._queue_layout.setContentsMargins(0, 0, 0, 0)
        self._queue_layout.setSpacing(6)
        self._queue_scroll.setWidget(self._queue_container)
        lay.addWidget(self._queue_scroll, 1)

        # Agent Answer Card
        self._answer_card = QFrame()
        self._answer_card.setObjectName("AnswerCard")
        self._answer_card.setVisible(False)
        ans_lay = QVBoxLayout(self._answer_card)
        ans_lay.setContentsMargins(12, 9, 12, 9)
        ans_lay.setSpacing(6)
        ans_hdr = QHBoxLayout()
        ans_tag = QLabel("Agent Answer")
        ans_tag.setStyleSheet(f"color: {Palette.SKY}; font-size: 11px; font-weight: 700;")
        ans_hdr.addWidget(ans_tag)
        ans_hdr.addStretch(1)
        copy_ans_btn = QPushButton("Copy")
        copy_ans_btn.clicked.connect(self._copy_answer)
        ans_hdr.addWidget(copy_ans_btn)
        ans_lay.addLayout(ans_hdr)
        self._answer_lbl = QLabel("")
        self._answer_lbl.setWordWrap(True)
        self._answer_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._answer_lbl.setStyleSheet(f"color: {Palette.INK}; font-size: 13px;")
        ans_lay.addWidget(self._answer_lbl)
        lay.addWidget(self._answer_card)

        # Error Banner
        self._error_card = QFrame()
        self._error_card.setObjectName("ErrorCard")
        self._error_card.setVisible(False)
        err_lay = QVBoxLayout(self._error_card)
        err_lay.setContentsMargins(12, 9, 12, 9)
        err_lay.setSpacing(6)
        self._error_lbl = QLabel("")
        self._error_lbl.setWordWrap(True)
        self._error_lbl.setStyleSheet(f"color: {Palette.INK}; font-size: 12px;")
        err_lay.addWidget(self._error_lbl)
        err_btns = QHBoxLayout()
        err_btns.setSpacing(8)
        retry_btn = QPushButton("Retry")
        retry_btn.clicked.connect(self._retry_last_task)
        err_btns.addWidget(retry_btn)
        err_settings_btn = QPushButton("Settings")
        err_settings_btn.clicked.connect(lambda: self.open_settings(0))
        err_btns.addWidget(err_settings_btn)
        copy_err_btn = QPushButton("Copy Report")
        copy_err_btn.clicked.connect(self._copy_error_report)
        err_btns.addWidget(copy_err_btn)
        err_btns.addStretch(1)
        err_lay.addLayout(err_btns)
        lay.addWidget(self._error_card)

        self._render_task_queue()
        self._tabs.addTab(tab, "Now && Queue")

    def _build_feed_tab(self) -> None:
        tab = QWidget()
        tab.setProperty("tabPage", True)
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        lbl = QLabel("Real-time Activity & Action Feed")
        lbl.setStyleSheet(f"color: {Palette.INK2}; font-size: 12px; font-weight: 600;")
        hdr.addWidget(lbl)
        hdr.addStretch(1)
        clr_btn = QPushButton("Clear Feed")
        clr_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clr_btn.clicked.connect(self._clear_feed)
        hdr.addWidget(clr_btn)
        lay.addLayout(hdr)

        self._feed_edit = QTextEdit()
        self._feed_edit.setReadOnly(True)
        self._feed_edit.setFont(QFont("Cascadia Mono", 9))
        self._feed_edit.setStyleSheet(
            f"background: {Palette.SURFACE_INPUT}; color: {Palette.INK2}; "
            f"border: 1px solid {Palette.BORDER}; border-radius: 10px; padding: 8px;"
        )
        lay.addWidget(self._feed_edit, 1)
        self._render_steps()
        self._tabs.addTab(tab, "Live Feed")

    def _build_history_tab(self) -> None:
        tab = QWidget()
        tab.setProperty("tabPage", True)
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self._history_search = QLineEdit()
        self._history_search.setPlaceholderText("Filter history by task, mode, or summary…")
        self._history_search.textChanged.connect(lambda _t: self._render_history())
        hdr.addWidget(self._history_search, 1)

        clear_btn = QPushButton("Clear")
        clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_btn.clicked.connect(self._clear_history)
        hdr.addWidget(clear_btn)
        lay.addLayout(hdr)

        self._history_scroll = QScrollArea()
        self._history_scroll.setWidgetResizable(True)
        self._history_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._history_container = QWidget()
        self._history_container.setProperty("scrollContainer", True)
        self._history_layout = QVBoxLayout(self._history_container)
        self._history_layout.setContentsMargins(0, 0, 0, 0)
        self._history_layout.setSpacing(6)
        self._history_scroll.setWidget(self._history_container)
        lay.addWidget(self._history_scroll, 1)

        self._render_history()
        self._tabs.addTab(tab, "History")

    def _build_bg_manager_tab(self) -> None:
        tab = QWidget()
        tab.setProperty("tabPage", True)
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(9)

        # Stats Banner Card
        stats_card = QFrame()
        stats_card.setObjectName("BgStatsBanner")
        hdr = QHBoxLayout(stats_card)
        hdr.setContentsMargins(12, 8, 12, 8)
        hdr.setSpacing(8)
        self._bg_summary_lbl = QLabel("BG Manager · Silent End Task Ready · Self-Protection 🔒 Active")
        self._bg_summary_lbl.setStyleSheet(f"color: {Palette.SKY}; font-size: 12px; font-weight: 700;")
        hdr.addWidget(self._bg_summary_lbl, 1)

        self._bg_refresh_btn = QPushButton("🔄 Refresh")
        self._bg_refresh_btn.setProperty("cursorPadBtn", True)
        self._bg_refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bg_refresh_btn.clicked.connect(self._refresh_bg_snapshot_async)
        hdr.addWidget(self._bg_refresh_btn)

        self._bg_taskmgr_btn = QPushButton("📋 TaskMgr (Bg)")
        self._bg_taskmgr_btn.setProperty("cursorPadBtn", True)
        self._bg_taskmgr_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bg_taskmgr_btn.clicked.connect(lambda: self._run_bg_action("launch", "task manager", False))
        hdr.addWidget(self._bg_taskmgr_btn)
        lay.addWidget(stats_card)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self._bg_app_input = QLineEdit()
        self._bg_app_input.setPlaceholderText("App name, exe, or PID (e.g. utorrent, chrome, notepad, 1234)…")
        self._bg_app_input.textChanged.connect(lambda _t: self._render_bg_snapshot(self._bg_snapshot))
        bar.addWidget(self._bg_app_input, 1)

        self._bg_launch_btn = QPushButton("▶ Open in Bg")
        self._bg_launch_btn.setProperty("cursorPadBtn", True)
        self._bg_launch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bg_launch_btn.clicked.connect(self._bg_launch_from_input)
        bar.addWidget(self._bg_launch_btn)

        self._bg_stop_btn = QPushButton("🤫 Silent End Task")
        self._bg_stop_btn.setObjectName("SilentEndBtn")
        self._bg_stop_btn.setToolTip("Terminate matching PID(s) directly in background without closing or focusing any window")
        self._bg_stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bg_stop_btn.clicked.connect(self._bg_silent_end_from_input)
        bar.addWidget(self._bg_stop_btn)
        lay.addLayout(bar)

        self._bg_scroll = QScrollArea()
        self._bg_scroll.setWidgetResizable(True)
        self._bg_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._bg_container = QWidget()
        self._bg_container.setProperty("scrollContainer", True)
        self._bg_layout = QVBoxLayout(self._bg_container)
        self._bg_layout.setContentsMargins(0, 0, 0, 0)
        self._bg_layout.setSpacing(6)
        self._bg_scroll.setWidget(self._bg_container)
        lay.addWidget(self._bg_scroll, 1)

        self._render_bg_snapshot(None)
        self._tabs.addTab(tab, "🫥 BG Manager")

    # ----------------------------------------------------------- Tray & Window Lifecycle

    def _setup_tray(self) -> None:
        self.tray_icon: QSystemTrayIcon | None = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(create_tray_icon(self._state), self)
        tray.setToolTip("SkyBlitz Windows Desktop Agent")

        menu = QMenu(self)
        self._tray_show_act = QAction("Show / Hide SkyBlitz", self)
        self._tray_show_act.triggered.connect(self.toggle_window_visibility)
        menu.addAction(self._tray_show_act)

        self._tray_overlay_act = QAction("Toggle Overlay", self)
        self._tray_overlay_act.triggered.connect(self._toggle_overlay)
        menu.addAction(self._tray_overlay_act)

        self._tray_turbo_act = QAction("Toggle Turbo", self)
        self._tray_turbo_act.triggered.connect(self._toggle_turbo)
        menu.addAction(self._tray_turbo_act)

        settings_act = QAction("Settings", self)
        settings_act.triggered.connect(lambda: self.open_settings(0))
        menu.addAction(settings_act)

        menu.addSeparator()
        quit_act = QAction("Quit", self)
        quit_act.triggered.connect(self._quit_from_tray)
        menu.addAction(quit_act)

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self.tray_icon = tray

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.toggle_window_visibility()

    def end_application(self) -> None:
        """Completely shut down SkyBlitz (overlay, brain, tray, workers, and main window)."""
        self.shutdown()
        try:
            self.close()
        except Exception:
            pass
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _quit_from_tray(self) -> None:
        self.end_application()

    def hide_to_tray(self) -> None:
        cur = get_foreground_hwnd()
        if cur:
            try:
                own_hwnd = int(self.winId())
            except Exception:
                own_hwnd = None
            if own_hwnd is None or cur != own_hwnd:
                self._saved_target_hwnd = cur
        self.hide()

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        if not self._win32_applied:
            self._win32_applied = True
            apply_dark_titlebar(self)
            set_exclude_from_capture(self, self.settings.exclude_from_capture)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.ActivationChange and not self.isActiveWindow() and not self._closing:
            cur = get_foreground_hwnd()
            if cur:
                try:
                    own_hwnd = int(self.winId())
                except Exception:
                    own_hwnd = None
                if own_hwnd is None or cur != own_hwnd:
                    self._saved_target_hwnd = cur
        super().changeEvent(event)

    def closeEvent(self, event: Any) -> None:
        self.shutdown()
        event.accept()

    # ----------------------------------------------------------- UI Helpers & 60 FPS Tick

    def _refresh_provider_bar(self) -> None:
        info = get_provider_info(self.settings.provider)
        spec = build_provider_spec(self.settings.provider, self.settings.model)
        self._model_chip.setText(spec)

        url = self.settings.base_url or info.default_base_url or ""
        host = (urlsplit(url).hostname or "").lower()
        is_local = info.is_local or host in ("127.0.0.1", "localhost", "::1")

        if is_local:
            self._security_chip.setText("Local")
            self._security_chip.setStyleSheet(
                f"background: {Palette.LANDED_SOFT}; color: {Palette.LANDED}; "
                "border: 1px solid rgba(16, 185, 129, 85); border-radius: 8px; "
                "padding: 3px 10px; font-size: 11px; font-weight: 700;"
            )
            self._egress_chip.setText("Offline / Localhost")
            self._egress_chip.setStyleSheet(
                f"background: {Palette.SURFACE_ELEV}; color: {Palette.INK2}; "
                f"border: 1px solid {Palette.BORDER}; border-radius: 8px; "
                "padding: 3px 9px; font-size: 11px;"
            )
        else:
            has_dpapi = bool(info.key_env and self.key_store.has_key(info.key_env))
            if has_dpapi:
                self._security_chip.setText("DPAPI Encrypted")
                self._security_chip.setStyleSheet(
                    f"background: {Palette.LANDED_SOFT}; color: {Palette.LANDED}; "
                    "border: 1px solid rgba(16, 185, 129, 85); border-radius: 8px; "
                    "padding: 3px 10px; font-size: 11px; font-weight: 700;"
                )
            else:
                self._security_chip.setText("Key Not Set" if info.needs_key else "Optional Key")
                fg = Palette.HOLD if info.needs_key else Palette.INK2
                bg = Palette.HOLD_SOFT if info.needs_key else Palette.SURFACE_ELEV
                bdr = "rgba(245, 158, 11, 85)" if info.needs_key else Palette.BORDER
                self._security_chip.setStyleSheet(
                    f"background: {bg}; color: {fg}; border: 1px solid {bdr}; "
                    "border-radius: 8px; padding: 3px 10px; font-size: 11px; font-weight: 700;"
                )
            cloud_label = f"Cloud · {host}" if host else "Cloud"
            cloud_disp = cloud_label if len(cloud_label) <= 36 else cloud_label[:35] + "…"
            self._egress_chip.setText(cloud_disp)
            self._egress_chip.setToolTip(url or cloud_label)
            self._egress_chip.setStyleSheet(
                f"background: {Palette.SKY_SOFT}; color: {Palette.SKY}; "
                "border: 1px solid rgba(56, 189, 248, 85); border-radius: 8px; "
                "padding: 3px 9px; font-size: 11px; font-weight: 600;"
            )

        deps = probe_dependencies()
        total = len(deps)
        ready = sum(1 for ok, _detail in deps.values() if ok)
        if ready == total:
            self._deps_btn.setText(f"{ready}/{total} Ready")
            self._deps_btn.setStyleSheet(
                f"background: {Palette.LANDED_SOFT}; color: {Palette.LANDED}; "
                "border: 1px solid rgba(16, 185, 129, 95); "
                "border-radius: 8px; padding: 3px 10px; font-size: 11px; font-weight: 700;"
            )
        else:
            missing = [k for k, (ok, _d) in deps.items() if not ok]
            self._deps_btn.setText(f"{ready}/{total} Ready · Warning")
            self._deps_btn.setToolTip(f"Missing: {', '.join(missing)}")
            self._deps_btn.setStyleSheet(
                f"background: {Palette.HOLD_SOFT}; color: {Palette.HOLD}; "
                "border: 1px solid rgba(245, 158, 11, 95); "
                "border-radius: 8px; padding: 3px 10px; font-size: 11px; font-weight: 700;"
            )

    def _refresh_mode_bar(self) -> None:
        for mode_key, btn in self._mode_buttons.items():
            btn.setProperty("selected", mode_key == self.settings.mode)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        turbo_on = bool(self.settings.turbo_mode)
        self._turbo_btn.setText("⚡ Turbo: ON" if turbo_on else "⚡ Turbo: OFF")
        self._turbo_btn.setProperty("active", turbo_on)
        self._turbo_btn.style().unpolish(self._turbo_btn)
        self._turbo_btn.style().polish(self._turbo_btn)

        live_on = bool(self.settings.live_enabled)
        self._live_btn.setText("● Live: ON" if live_on else "○ Live: OFF")
        self._live_btn.setProperty("active", live_on)
        self._live_btn.style().unpolish(self._live_btn)
        self._live_btn.style().polish(self._live_btn)

        if hasattr(self, "_voice_btn"):
            voice_on = bool(self.settings.speak_replies)
            self._voice_btn.setText("🔊 Voice: ON" if voice_on else "🔇 Voice: OFF")
            self._voice_btn.setProperty("active", voice_on)
            self._voice_btn.style().unpolish(self._voice_btn)
            self._voice_btn.style().polish(self._voice_btn)

        if hasattr(self, "_cursor_btn"):
            cur_on = bool(self._cursor_pad_visible)
            self._cursor_btn.setText("🎯 Cursor: ON" if cur_on else "🎯 Cursor: OFF")
            self._cursor_btn.setProperty("active", cur_on)
            self._cursor_btn.style().unpolish(self._cursor_btn)
            self._cursor_btn.style().polish(self._cursor_btn)

        if hasattr(self, "_non_display_btn"):
            nd_on = bool(self.non_display.enabled)
            self._non_display_btn.setText("🫥 Non-Display: ON" if nd_on else "🫥 Non-Display: OFF")
            self._non_display_btn.setProperty("active", nd_on)
            self._non_display_btn.style().unpolish(self._non_display_btn)
            self._non_display_btn.style().polish(self._non_display_btn)

    def _set_state(self, state: str, detail: str = "") -> None:
        self._state = state
        _accent, _pill_bg, word = buddy_style(state)
        self._drop_widget.set_state(state)
        self._status_pill.set_state(state)
        if detail:
            self._subtitle_lbl.setText(detail[:64])
        if hasattr(self, "_waveform"):
            if state in ("working", "thinking", "connecting", "error"):
                wave_state = state
            elif self.mic_capture.running or self.settings.live_enabled:
                wave_state = "listening"
            else:
                wave_state = state
            self._waveform.set_state(wave_state)
        if self.tray_icon is not None:
            try:
                self.tray_icon.setIcon(create_tray_icon(state))
                self.tray_icon.setToolTip(f"SkyBlitz · {word}" + (f" — {detail[:40]}" if detail else ""))
            except Exception:
                pass
        if hasattr(self, "overlay") and self.overlay is not None:
            try:
                _call_optional(self.overlay, ("set_status",), state, f"SkyBlitz · {word}", detail)
            except Exception:
                pass

    def _on_frame_tick(self) -> None:
        if self._closing:
            return
        # 1. Drain WS & worker queue events
        for _ in range(64):
            try:
                ev = self._events.get_nowait()
            except queue.Empty:
                break
            self._handle_event(ev)

        # 2. Sync live audio RMS level to 60 FPS VoiceWaveformWidget
        if self.mic_capture.running or self.settings.live_enabled:
            self._waveform.set_level(self._mic_level)
        else:
            self._mic_level *= 0.85
            self._waveform.set_level(self._mic_level)

        # 3. Live elapsed clocks
        now = time.monotonic()
        if self._task_start_ts is not None:
            elapsed = max(0.0, now - self._task_start_ts)
            self._elapsed_lbl.setText(f"{elapsed:.1f}s")
        for item in self._tasks:
            lbl = self._task_row_clocks.get(item.task_id)
            if lbl is None:
                continue
            if item.status in ("Running", "Instant") and item.started_ts is not None and item.ended_ts is None:
                lbl.setText(_format_elapsed((now - item.started_ts) * 1000.0))
            elif item.status == "Queued":
                lbl.setText(f"wait {(now - item.created_ts):.0f}s")

    def _on_mic_chunk(self, pcm_bytes: bytes) -> None:
        self._mic_level = _pcm16_rms_level(pcm_bytes)
        self.ws.send_audio_chunk(pcm_bytes)

    def _append_step(self, line: str, kind: str = "info") -> None:
        stamp = time.strftime("%H:%M:%S")
        safe = redact(line)
        lowered = safe.lower()
        if kind == "info":
            if safe.startswith("⚡"):
                kind = "instant"
            elif lowered.startswith("live [user]"):
                kind = "live_user"
            elif lowered.startswith("live [agent]") or lowered.startswith("say:"):
                kind = "live_agent"
            elif lowered.startswith("cmd"):
                kind = "cmd"
            elif "error" in lowered or "failed" in lowered:
                kind = "error"
        self._steps.append((stamp, kind, safe))
        if len(self._steps) > 250:
            self._steps = self._steps[-250:]
        self._render_steps()

    def _clear_feed(self) -> None:
        self._steps.clear()
        self._render_steps()

    def _render_steps(self) -> None:
        if not hasattr(self, "_feed_edit"):
            return
        if not self._steps:
            self._feed_edit.setHtml(
                f"<span style='color:{Palette.INK3};'>Live actions, transcripts, and commands will appear here.</span>"
            )
            return
        color_map = {
            "instant": Palette.SKY,
            "live_user": Palette.HOLD,
            "live_agent": Palette.LANDED,
            "cmd": Palette.CANOPY_HI,
            "error": Palette.CUTAWAY,
            "info": Palette.INK2,
        }
        rows: list[str] = []
        for stamp, kind, text in self._steps:
            fg = color_map.get(kind, Palette.INK2)
            rows.append(
                f"<div style='margin:2px 0;'>"
                f"<span style='color:{Palette.INK3};'>[{html.escape(stamp)}]</span> "
                f"<span style='color:{fg};'>{html.escape(text)}</span>"
                f"</div>"
            )
        self._feed_edit.setHtml("".join(rows))
        self._feed_edit.moveCursor(QTextCursor.MoveOperation.End)

    def _show_answer(self, text: str) -> None:
        self._last_answer_text = text
        if text:
            self._answer_lbl.setText(text)
            self._answer_card.setVisible(True)
        else:
            self._answer_card.setVisible(False)

    def _show_error(self, text: str) -> None:
        self._last_error_text = redact(text)
        if self._last_error_text:
            self._error_lbl.setText(self._last_error_text)
            self._error_card.setVisible(True)
        else:
            self._error_card.setVisible(False)

    def _clear_layout(self, layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _render_task_queue(self) -> None:
        if not hasattr(self, "_queue_layout"):
            return
        self._task_row_clocks.clear()
        self._clear_layout(self._queue_layout)

        total = len(self._tasks)
        active = sum(1 for t in self._tasks if t.status in ("Instant", "Running", "Queued"))
        self._queue_count_lbl.setText(f"{active} active · {total} total" if active else f"{total} tasks")

        if not self._tasks:
            empty = QLabel("Queue is empty — submit one or more prompts back-to-back (or separated by ; / newline).")
            empty.setWordWrap(True)
            empty.setStyleSheet(f"color: {Palette.INK3}; font-size: 12px; padding: 14px 8px;")
            self._queue_layout.addWidget(empty)
            self._queue_layout.addStretch(1)
            return

        now = time.monotonic()
        for item in self._tasks:
            row = QFrame()
            row.setObjectName("TaskRowCard")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 6, 10, 6)
            rl.setSpacing(8)

            fg, bg = _TASK_CHIP_COLORS.get(item.status, (Palette.INK2, Palette.SURFACE_ELEV))
            chip_text = f"⚡ {item.status}" if item.kind == "instant" and item.status in ("Instant", "Done") else item.status
            chip = QLabel(chip_text)
            chip.setFixedWidth(86)
            chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            chip.setStyleSheet(
                f"background: {bg}; color: {fg}; border-radius: 6px; padding: 3px 6px; "
                "font-size: 11px; font-weight: 700;"
            )
            rl.addWidget(chip)

            display_text = item.text if len(item.text) <= 58 else item.text[:57] + "…"
            title_lbl = QLabel(display_text)
            title_lbl.setToolTip(item.text)
            title_fg = Palette.INK if item.status in ("Instant", "Running", "Queued") else Palette.INK2
            title_lbl.setStyleSheet(f"color: {title_fg}; font-size: 12px;")
            rl.addWidget(title_lbl, 1)

            if item.elapsed_ms is not None:
                clock_txt = _format_elapsed(item.elapsed_ms)
            elif item.status in ("Running", "Instant") and item.started_ts is not None:
                clock_txt = _format_elapsed((now - item.started_ts) * 1000.0)
            elif item.status == "Queued":
                clock_txt = f"wait {(now - item.created_ts):.0f}s"
            else:
                clock_txt = "—"
            clock_lbl = QLabel(clock_txt)
            clock_lbl.setFixedWidth(68)
            clock_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            clock_lbl.setFont(QFont("Cascadia Mono", 9))
            clock_lbl.setStyleSheet(f"color: {Palette.INK3};")
            rl.addWidget(clock_lbl)
            self._task_row_clocks[item.task_id] = clock_lbl

            cancel_btn = QPushButton("Cancel")
            cancel_btn.setEnabled(item.status in ("Queued", "Running", "Instant"))
            cancel_btn.clicked.connect(lambda _chk=False, tid=item.task_id: self._cancel_task(tid))
            rl.addWidget(cancel_btn)

            rerun_btn = QPushButton("Re-run")
            rerun_btn.clicked.connect(lambda _chk=False, txt=item.text: self._enqueue_task(txt))
            rl.addWidget(rerun_btn)

            self._queue_layout.addWidget(row)
        self._queue_layout.addStretch(1)

    def _render_history(self) -> None:
        if not hasattr(self, "_history_layout"):
            return
        self._clear_layout(self._history_layout)
        query = self._history_search.text().strip().casefold() if hasattr(self, "_history_search") else ""

        entries = list(reversed(self.history))
        if query:
            entries = [
                e
                for e in entries
                if query in e.task.casefold()
                or query in e.summary.casefold()
                or query in e.mode.casefold()
                or query in e.status.casefold()
            ]

        if not entries:
            msg = "No matching history entries." if query else "No task history yet."
            lbl = QLabel(msg)
            lbl.setStyleSheet(f"color: {Palette.INK3}; font-size: 12px; padding: 14px 8px;")
            self._history_layout.addWidget(lbl)
            self._history_layout.addStretch(1)
            return

        for entry in entries[:80]:
            card = QFrame()
            card.setObjectName("HistoryRowCard")
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            cl = QHBoxLayout(card)
            cl.setContentsMargins(10, 8, 10, 8)
            cl.setSpacing(8)

            t_str = time.strftime("%m-%d %H:%M", time.localtime(entry.timestamp))
            time_lbl = QLabel(t_str)
            time_lbl.setFixedWidth(88)
            time_lbl.setFont(QFont("Cascadia Mono", 8))
            time_lbl.setStyleSheet(f"color: {Palette.INK3};")
            cl.addWidget(time_lbl)

            mode_chip = QLabel(entry.mode)
            mode_chip.setFixedWidth(78)
            mode_chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            mode_chip.setStyleSheet(
                f"background: {Palette.SURFACE_ELEV}; color: {Palette.INK2}; border-radius: 6px; "
                "padding: 2px 6px; font-size: 10px; font-weight: 600;"
            )
            cl.addWidget(mode_chip)

            st_ok = entry.status == "done"
            st_fg = Palette.LANDED if st_ok else (Palette.CUTAWAY if entry.status == "error" else Palette.HOLD)
            st_bg = Palette.LANDED_SOFT if st_ok else (Palette.CUTAWAY_SOFT if entry.status == "error" else Palette.HOLD_SOFT)
            st_chip = QLabel(entry.status)
            st_chip.setFixedWidth(64)
            st_chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            st_chip.setStyleSheet(
                f"background: {st_bg}; color: {st_fg}; border-radius: 6px; padding: 2px 6px; "
                "font-size: 10px; font-weight: 700;"
            )
            cl.addWidget(st_chip)

            txt_col = QVBoxLayout()
            txt_col.setSpacing(2)
            task_lbl = QLabel(entry.task or entry.summary)
            task_lbl.setStyleSheet(f"color: {Palette.INK}; font-size: 12px; font-weight: 600;")
            txt_col.addWidget(task_lbl)
            if entry.summary and entry.summary != entry.task:
                sum_lbl = QLabel(entry.summary[:120])
                sum_lbl.setStyleSheet(f"color: {Palette.INK3}; font-size: 11px;")
                txt_col.addWidget(sum_lbl)
            cl.addLayout(txt_col, 1)

            dur_lbl = QLabel(f"{entry.duration_s:.1f}s")
            dur_lbl.setFixedWidth(48)
            dur_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            dur_lbl.setFont(QFont("Cascadia Mono", 8))
            dur_lbl.setStyleSheet(f"color: {Palette.INK3};")
            cl.addWidget(dur_lbl)

            load_btn = QPushButton("Load")
            load_btn.clicked.connect(lambda _chk=False, t=entry.task: self._load_history_task(t))
            cl.addWidget(load_btn)

            rerun_btn = QPushButton("Re-run")
            rerun_btn.clicked.connect(lambda _chk=False, t=entry.task: self._rerun_history_task(t))
            cl.addWidget(rerun_btn)

            self._history_layout.addWidget(card)
        self._history_layout.addStretch(1)

    def _load_history_task(self, text: str) -> None:
        if text:
            self._prompt_edit.setPlainText(text)
            self._prompt_edit.setFocus()

    def _rerun_history_task(self, text: str) -> None:
        if text:
            self._enqueue_task(text)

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
        """Ultra-fast <30 ms bypass for spoken Live commands like 'Open Notepad'."""
        if self.settings.mode in ("dry-run", "guide"):
            return
        clean = text.strip().rstrip(".!?")
        if not clean or not _match_fast(clean):
            return
        norm_key = clean.casefold()
        now = time.monotonic()
        # Prune stale dedupe entries so dict never grows unbounded
        if len(self._live_fast_recent) > 64:
            self._live_fast_recent = {k: v for k, v in self._live_fast_recent.items() if now - v < 15.0}
        if now - self._live_fast_recent.get(norm_key, 0.0) < 5.0:
            return
        self._live_fast_recent[norm_key] = now
        self._append_step(f"⚡ instant voice: {clean}", kind="instant")
        item = self._new_task_item(clean, "instant", kind="instant", status="Instant")
        item.started_ts = now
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

    def _toggle_turbo(self) -> None:
        self.settings.turbo_mode = not self.settings.turbo_mode
        if self.settings.turbo_mode:
            self._pre_turbo_confirm_risky = self.settings.confirm_risky
            self.settings.confirm_risky = False
        else:
            self.settings.confirm_risky = self._pre_turbo_confirm_risky
        save_settings(self.settings)
        self.ws.update_config(confirm_risky=False if self.settings.turbo_mode else self.settings.confirm_risky)
        self._refresh_mode_bar()
        self._append_step(
            "⚡ Turbo ON (auto-approve normal actions in <1 ms; hard safety DENY rules stay active)"
            if self.settings.turbo_mode
            else "Turbo OFF (confirmations restored)"
        )

    def toggle_turbo(self) -> None:
        self._toggle_turbo()

    def _toggle_voice(self) -> None:
        new_val = not self.settings.speak_replies
        self.settings.speak_replies = new_val
        save_settings(self.settings)
        self.ws.update_config(speak_replies=new_val)
        self.tts.set_enabled(new_val)
        self._refresh_mode_bar()
        self._append_step(
            "🔊 Agent voice output ON (real Gemini Live audio + Windows TTS)"
            if new_val
            else "🔇 Agent voice output muted"
        )
        # If Live is already running, restart Live cleanly so Gemini audio output toggles.
        if self.settings.live_enabled and self.ws.connected:
            self.ws.set_live(False)
            self.ws.set_live(True, speak=new_val)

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
            ok = self.ws.set_live(True, speak=self.settings.speak_replies)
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
        self._set_state(self._state)

    def toggle_live(self) -> None:
        self._toggle_live()

    def _build_cursor_pad(self) -> QFrame:
        pad = QFrame()
        pad.setObjectName("CursorPadCard")
        lay = QVBoxLayout(pad)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        title = QLabel("🎯 Independent SkyBlitz Cursor")
        title.setStyleSheet(f"color: {Palette.LANDED}; font-size: 12px; font-weight: 700;")
        hdr.addWidget(title)

        cx, cy = self.cursor.position()
        self._cursor_pos_lbl = QLabel(f"X: {int(round(cx))}  Y: {int(round(cy))}")
        self._cursor_pos_lbl.setFont(QFont("Cascadia Mono", 9))
        self._cursor_pos_lbl.setStyleSheet(f"color: {Palette.INK2};")
        hdr.addWidget(self._cursor_pos_lbl)
        hdr.addStretch(1)

        self._cursor_center_btn = QPushButton("Center")
        self._cursor_center_btn.setProperty("cursorPadBtn", True)
        self._cursor_center_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cursor_center_btn.clicked.connect(lambda: self._run_cursor_op("center"))
        hdr.addWidget(self._cursor_center_btn)
        lay.addLayout(hdr)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(6)

        step = self.cursor.step_px
        self._cursor_left_btn = QPushButton("← Left")
        self._cursor_up_btn = QPushButton("↑ Up")
        self._cursor_down_btn = QPushButton("↓ Down")
        self._cursor_right_btn = QPushButton("→ Right")
        self._cursor_click_btn = QPushButton("Click")
        self._cursor_rclick_btn = QPushButton("Right Click")
        self._cursor_dclick_btn = QPushButton("Double Click")
        self._cursor_scroll_up_btn = QPushButton("Scroll ↑")
        self._cursor_scroll_dn_btn = QPushButton("Scroll ↓")

        specs = [
            (self._cursor_left_btn, lambda: self._run_cursor_op("move_by", -step, 0)),
            (self._cursor_up_btn, lambda: self._run_cursor_op("move_by", 0, -step)),
            (self._cursor_down_btn, lambda: self._run_cursor_op("move_by", 0, step)),
            (self._cursor_right_btn, lambda: self._run_cursor_op("move_by", step, 0)),
            (self._cursor_click_btn, lambda: self._run_cursor_op("click")),
            (self._cursor_rclick_btn, lambda: self._run_cursor_op("right_click")),
            (self._cursor_dclick_btn, lambda: self._run_cursor_op("double_click")),
            (self._cursor_scroll_up_btn, lambda: self._run_cursor_op("scroll", "up")),
            (self._cursor_scroll_dn_btn, lambda: self._run_cursor_op("scroll", "down")),
        ]
        for btn, fn in specs:
            btn.setProperty("cursorPadBtn", True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(fn)
            ctrl.addWidget(btn)
        ctrl.addStretch(1)
        lay.addLayout(ctrl)
        return pad

    def _toggle_cursor_pad(self) -> None:
        self._cursor_pad_visible = not self._cursor_pad_visible
        self._cursor_pad.setVisible(self._cursor_pad_visible)
        self.cursor.set_enabled(self._cursor_pad_visible)
        self._refresh_mode_bar()
        if hasattr(self, "overlay") and self.overlay is not None:
            try:
                _call_optional(self.overlay, ("set_cursor_mode",), self._cursor_pad_visible)
                if self._cursor_pad_visible and self.settings.overlay_enabled:
                    cx, cy = self.cursor.position()
                    _call_optional(self.overlay, ("set_target",), cx, cy, label="Cursor")
            except Exception:
                pass
        self._append_step(
            "🎯 SkyBlitz independent cursor pad ON"
            if self._cursor_pad_visible
            else "🎯 SkyBlitz cursor pad minimized"
        )

    def _run_cursor_op(self, op: str, *args: Any) -> None:
        def _exec() -> None:
            if op == "center":
                self.cursor.center()
            elif op == "move_by":
                self.cursor.move_by(float(args[0]), float(args[1]))
            elif op == "move_to":
                self.cursor.move_to(float(args[0]), float(args[1]))
            elif op == "click":
                self.cursor.click()
            elif op == "right_click":
                self.cursor.right_click()
            elif op == "double_click":
                self.cursor.double_click()
            elif op == "scroll":
                self.cursor.scroll_direction(str(args[0]))

        self._task_pool.submit(_exec)

    def _on_cursor_event(self, ev: CursorEvent) -> None:
        self._events.put(
            GuiEvent(
                "cursor.event",
                {
                    "action": ev.action,
                    "x": ev.x,
                    "y": ev.y,
                    "label": ev.label,
                    "ok": ev.ok,
                    "detail": ev.detail,
                },
            )
        )

    def _on_non_display_event(self, kind: str, payload: dict[str, Any]) -> None:
        self._events.put(GuiEvent("bg.event", {"kind": kind, **payload}))

    def _toggle_non_display(self) -> None:
        enabled = not self.non_display.enabled
        self.non_display.set_enabled(enabled)
        self._refresh_mode_bar()
        if enabled:
            try:
                self.screen_capture.stop()
            except Exception:
                pass
            if self.settings.mode != "background":
                self._select_mode("background")
            if hasattr(self, "_tabs"):
                self._tabs.setCurrentIndex(3)
            self._refresh_bg_snapshot_async()
            self._append_step("🫥 Non-Display Background Manager ON (display capture paused, self-protection 🔒 active)")
        else:
            self._append_step("🫥 Non-Display Background Manager OFF")

    def _refresh_bg_snapshot_async(self) -> None:
        def _work() -> None:
            snap = self.non_display.snapshot()
            self._events.put(GuiEvent("bg.snapshot", {"snapshot": snap}))

        self._task_pool.submit(_work)

    def _run_bg_action(self, op: str, target: str, hidden: bool = False) -> None:
        clean = (target or "").strip()
        if not clean:
            return

        def _work() -> None:
            if op == "launch":
                res = self.non_display.launch_background(clean, hidden=hidden)
            elif op == "silent_end":
                res = self.non_display.silent_end_task(clean)
            elif op == "stop":
                res = self.non_display.stop_app(clean)
            elif op == "minimize":
                res = self.non_display.window_action(clean, "minimize")
            else:
                res = self.non_display.status()
            snap = self.non_display.snapshot()
            self._events.put(GuiEvent("bg.action", {"result": res, "snapshot": snap}))

        self._task_pool.submit(_work)

    def _bg_launch_from_input(self) -> None:
        target = self._bg_app_input.text().strip() if hasattr(self, "_bg_app_input") else ""
        if target:
            self._run_bg_action("launch", target, False)

    def _bg_stop_from_input(self) -> None:
        target = self._bg_app_input.text().strip() if hasattr(self, "_bg_app_input") else ""
        if target:
            self._run_bg_action("stop", target, False)

    def _bg_silent_end_from_input(self) -> None:
        target = self._bg_app_input.text().strip() if hasattr(self, "_bg_app_input") else ""
        if target:
            self._run_bg_action("silent_end", target, False)

    def _render_bg_snapshot(self, snap: BackgroundSnapshot | None) -> None:
        if not hasattr(self, "_bg_layout"):
            return
        self._bg_snapshot = snap
        self._clear_layout(self._bg_layout)
        if snap is None:
            lbl = QLabel("Click 🔄 Refresh or toggle 🫥 Non-Display: ON to inspect running PIDs & use Silent End Task.")
            lbl.setStyleSheet(f"color: {Palette.INK3}; font-size: 12px; padding: 14px 8px;")
            self._bg_layout.addWidget(lbl)
            self._bg_layout.addStretch(1)
            return

        self._bg_summary_lbl.setText(
            f"Procs: {snap.total_processes} · Apps: {snap.total_apps} · Win: {snap.total_windows} · Protected: {snap.protected_count} 🔒"
        )
        ram = system_resource_usage()
        if ram.get("ram_total_gb", 0.0) > 0:
            self._bg_summary_lbl.setText(
                self._bg_summary_lbl.text()
                + f" · RAM: {ram['ram_used_gb']:.1f}/{ram['ram_total_gb']:.1f} GB ({ram['ram_pct']:.0f}%)"
            )
        query = self._bg_app_input.text().strip().casefold() if hasattr(self, "_bg_app_input") else ""
        apps = [
            a
            for a in snap.apps
            if not query
            or query in a.exe.casefold()
            or query in a.display_name.casefold()
            or any(query in str(pid) for pid in a.pids)
            or any(query in t.casefold() for t in a.titles)
        ]

        for grp in apps[:60]:
            row = QFrame()
            row.setObjectName("HistoryRowCard")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 7, 10, 7)
            rl.setSpacing(8)

            info_col = QVBoxLayout()
            info_col.setSpacing(1)
            name_lbl = QLabel(f"{grp.display_name} ({grp.exe})")
            name_lbl.setStyleSheet(f"color: {Palette.INK}; font-size: 12px; font-weight: 600;")
            info_col.addWidget(name_lbl)

            pid_preview = ", ".join(str(p) for p in grp.pids[:4])
            if len(grp.pids) > 4:
                pid_preview += f" +{len(grp.pids) - 4}"
            pid_lbl = QLabel(f"PID{'s' if len(grp.pids) > 1 else ''}: {pid_preview}")
            pid_lbl.setFont(QFont("Cascadia Mono", 8))
            pid_lbl.setStyleSheet(f"color: {Palette.INK3};")
            info_col.addWidget(pid_lbl)
            rl.addLayout(info_col, 1)

            cnt_lbl = QLabel(f"×{grp.count}")
            cnt_lbl.setFixedWidth(40)
            cnt_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cnt_lbl.setFont(QFont("Cascadia Mono", 9))
            cnt_lbl.setStyleSheet(
                f"background: {Palette.SURFACE_ELEV}; color: {Palette.SKY}; border-radius: 6px; padding: 2px 6px; font-weight: 700;"
            )
            rl.addWidget(cnt_lbl)

            win_lbl = QLabel(f"{grp.visible_windows}w · {grp.memory_mb:.0f} MB")
            win_lbl.setFixedWidth(92)
            win_lbl.setFont(QFont("Cascadia Mono", 8))
            win_lbl.setStyleSheet(f"color: {Palette.INK3};")
            rl.addWidget(win_lbl)

            if grp.protected:
                lock_lbl = QLabel("🔒 Protected")
                lock_lbl.setFixedWidth(92)
                lock_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                lock_lbl.setStyleSheet(
                    f"background: {Palette.LANDED_SOFT}; color: {Palette.LANDED}; border-radius: 6px; padding: 3px 6px; font-size: 10px; font-weight: 700;"
                )
                rl.addWidget(lock_lbl)
            else:
                hide_btn = QPushButton("Hide")
                hide_btn.setProperty("cursorPadBtn", True)
                hide_btn.setToolTip(f"Hide {grp.display_name} window in background")
                hide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                hide_btn.clicked.connect(lambda _chk=False, exe=grp.exe: self._run_bg_action("minimize", exe))
                rl.addWidget(hide_btn)

                silent_btn = QPushButton("Silent End")
                silent_btn.setObjectName("SilentEndBtn")
                silent_btn.setToolTip(f"Silently terminate {grp.display_name} (PID {pid_preview}) with zero popup dialogs")
                silent_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                silent_btn.clicked.connect(lambda _chk=False, exe=grp.exe: self._run_bg_action("silent_end", exe))
                rl.addWidget(silent_btn)

            self._bg_layout.addWidget(row)
        self._bg_layout.addStretch(1)


    def _toggle_more_drawer(self) -> None:
        if not hasattr(self, "_more_drawer"):
            return
        vis = not self._more_drawer.isVisible()
        self._more_drawer.setVisible(vis)
        if hasattr(self, "_more_btn"):
            self._more_btn.setText("Less ▴" if vis else "More ▾")

    def _prompt_analyze_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Folder to Analyze")
        if not folder:
            return
        self._append_step(f"📁 Analyzing folder: {folder}")

        def _work() -> None:
            try:
                rep = analyze_folder(folder)
                md = rep.to_markdown()
                self._events.put(GuiEvent("folder.analyzed", {"ok": True, "markdown": md, "path": folder}))
            except Exception as exc:
                self._events.put(GuiEvent("folder.analyzed", {"ok": False, "error": str(exc), "path": folder}))

        self._task_pool.submit(_work)

    def _build_skills_tab(self) -> None:
        self._skill_mgr = get_skill_manager()
        tab = QWidget()
        tab.setProperty("tabPage", True)
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        self._skills_summary_lbl = QLabel("Custom Skills (skill.md)")
        self._skills_summary_lbl.setStyleSheet(f"color: {Palette.SKY}; font-size: 12px; font-weight: 700;")
        hdr.addWidget(self._skills_summary_lbl, 1)

        import_btn = QPushButton("+ Import skill.md")
        import_btn.setProperty("cursorPadBtn", True)
        import_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        import_btn.clicked.connect(self._import_skill_file)
        hdr.addWidget(import_btn)
        lay.addLayout(hdr)

        self._skills_scroll = QScrollArea()
        self._skills_scroll.setWidgetResizable(True)
        self._skills_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._skills_container = QWidget()
        self._skills_container.setProperty("scrollContainer", True)
        self._skills_layout = QVBoxLayout(self._skills_container)
        self._skills_layout.setContentsMargins(0, 0, 0, 0)
        self._skills_layout.setSpacing(6)
        self._skills_scroll.setWidget(self._skills_container)
        lay.addWidget(self._skills_scroll, 1)

        self._render_skills()
        self._tabs.addTab(tab, "🧩 Skills")

    def _import_skill_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import Custom Skill File",
            "",
            "Markdown Skills (*.md);;All Files (*.*)",
        )
        if not path:
            return
        try:
            rec = self._skill_mgr.import_skill(path, enabled=True)
            self._append_step(f"🧩 Imported skill: {rec.name}")
            self._render_skills()
        except Exception as exc:
            self._show_error(f"Could not import skill: {exc}")

    def _render_skills(self) -> None:
        if not hasattr(self, "_skills_layout"):
            return
        self._clear_layout(self._skills_layout)
        skills = self._skill_mgr.list_skills()
        enabled_count = sum(1 for s in skills if s.enabled)
        self._skills_summary_lbl.setText(f"Custom Skills: {enabled_count}/{len(skills)} active")
        if not skills:
            lbl = QLabel("No skills imported yet. Click '+ Import skill.md' to add custom instructions.")
            lbl.setStyleSheet(f"color: {Palette.INK3}; font-size: 12px; padding: 14px 8px;")
            self._skills_layout.addWidget(lbl)
            self._skills_layout.addStretch(1)
            return

        for rec in skills:
            row = QFrame()
            row.setObjectName("HistoryRowCard")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 7, 10, 7)
            rl.setSpacing(8)

            chk = QCheckBox(rec.name)
            chk.setChecked(rec.enabled)
            chk.setStyleSheet(f"color: {Palette.INK}; font-size: 12px; font-weight: 600;")
            chk.toggled.connect(
                lambda checked, slug=rec.slug: (
                    self._skill_mgr.set_enabled(slug, checked),
                    self._render_skills(),
                )
            )
            rl.addWidget(chk)

            if rec.description:
                desc = QLabel(rec.description[:70])
                desc.setStyleSheet(f"color: {Palette.INK3}; font-size: 11px;")
                rl.addWidget(desc, 1)
            else:
                rl.addStretch(1)

            rem_btn = QPushButton("Remove")
            rem_btn.setProperty("cursorPadBtn", True)
            rem_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            rem_btn.clicked.connect(
                lambda _chk=False, slug=rec.slug: (
                    self._skill_mgr.remove_skill(slug),
                    self._render_skills(),
                )
            )
            rl.addWidget(rem_btn)
            self._skills_layout.addWidget(row)
        self._skills_layout.addStretch(1)

    def _toggle_overlay(self) -> None:
        self.settings.overlay_enabled = not self.settings.overlay_enabled
        save_settings(self.settings)
        self._overlay_btn.setText("Overlay: ON" if self.settings.overlay_enabled else "Overlay: OFF")
        self._set_style_prop(self._overlay_btn, "active", bool(self.settings.overlay_enabled))
        _call_optional(self.overlay, ("set_visible",), self.settings.overlay_enabled)

    def toggle_overlay(self) -> None:
        self._toggle_overlay()

    def _toggle_mic(self) -> None:
        if self.mic_capture.running:
            self.mic_capture.stop()
            self.ws.send_audio_end()
            self._mic_level = 0.0
            self._mic_btn.setText("Mic")
            self._mic_btn.setProperty("active", False)
            self._mic_btn.style().unpolish(self._mic_btn)
            self._mic_btn.style().polish(self._mic_btn)
            self._set_state("ready" if self.ws.connected else "offline", "Microphone stopped")
            self._append_step("microphone stopped")
            return

        ok, msg = self.mic_capture.start()
        if not ok:
            self._append_step(f"microphone: {msg}", kind="error")
            self._show_error(msg)
            return
        self.screen_capture.start()
        self._mic_btn.setText("Stop Mic")
        self._mic_btn.setProperty("active", True)
        self._mic_btn.style().unpolish(self._mic_btn)
        self._mic_btn.style().polish(self._mic_btn)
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
        self._tabs.setCurrentIndex(0)

        # Ultra-fast local match before LLM brain
        if _match_fast(clean):
            item = self._new_task_item(clean, self.settings.mode, kind="instant", status="Instant")
            item.started_ts = time.monotonic()
            self._now_task_lbl.setText(f"⚡ Instant · {clean[:72]}")
            self._append_step(f"⚡ instant: {clean}", kind="instant")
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

        # Standard LLM task path (FIFO queue)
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

        if item.mode == "drive" and self._saved_target_hwnd:
            restore_foreground_hwnd(self._saved_target_hwnd)

        self._active_task_text = item.text
        self._last_task_text = item.text
        self._task_start_ts = item.started_ts
        self._show_error("")
        self._show_answer("")
        self._now_task_lbl.setText(item.text[:90])
        self._append_step(f"sent ({item.mode}): {item.text}")
        self._set_state("thinking", "Sending to brain…")
        self._render_task_queue()

        task_payload = item.text
        if hasattr(self, "_skill_mgr"):
            skill_ctx = self._skill_mgr.active_instructions(max_chars=4000)
            if skill_ctx:
                task_payload = f"[Active Custom Skills]\n{skill_ctx}\n\n[User Task]\n{item.text}"
        sent = self.ws.send_task(task_payload, item.mode)
        if not sent:
            item.status = "Error"
            item.ended_ts = time.monotonic()
            item.elapsed_ms = 0.0
            self._active_llm_task = None
            self._task_start_ts = None
            self._show_error("Could not send task — WebSocket disconnected.")
            self._render_task_queue()

    def _submit_prompt(self) -> None:
        text = self._prompt_edit.toPlainText().strip()
        if not text:
            return
        self._prompt_edit.clear()
        self.submit_text(text)

    def submit_text(self, text: str) -> None:
        """Submit a single prompt or multi-line / semicolon-separated batch."""
        clean = (text or "").strip()
        if not clean:
            return
        lines = [ln.strip() for ln in clean.replace(";", "\n").splitlines() if ln.strip()]
        if len(lines) > 1:
            self._append_step(f"⚡ batch queued: {len(lines)} commands", kind="instant")
            for line in lines:
                self._enqueue_task(line)
        else:
            self._enqueue_task(clean)

    def _retry_last_task(self) -> None:
        if self._last_error_text.startswith("Live:") or (not self._last_task_text and self.settings.live_enabled):
            self._show_error("")
            if not self.settings.live_enabled:
                self.settings.live_enabled = True
                save_settings(self.settings)
                self._refresh_mode_bar()
            if not self.ws.connected:
                self.restart_brain_async()
            else:
                self.ws.set_live(True, speak=self.settings.speak_replies)
                self.screen_capture.start()
            self._append_step("Retrying Live mode…")
            return
        if self._last_task_text:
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
        self._mic_level = 0.0
        self._mic_btn.setText("Mic")
        self._mic_btn.setProperty("active", False)
        self._mic_btn.style().unpolish(self._mic_btn)
        self._mic_btn.style().polish(self._mic_btn)
        self._append_step("stop requested")
        self._set_state("paused", "Stopped by user")
        self._hide_confirm()
        self._render_task_queue()

    def _copy_answer(self) -> None:
        if self._last_answer_text:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(self._last_answer_text)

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
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(redact(report))

    def _show_confirm(self, kind: str, req_id: str, summary: str) -> None:
        self._pending_confirm = (kind, req_id)
        title = "Drive Control Requested" if kind == "drive" else "Confirm Risky Action"
        self._confirm_title.setText(title)
        self._confirm_summary.setText(summary)
        self._confirm_card.setVisible(True)
        self._confirm_anim.stop()
        self._confirm_anim.setStartValue(self._confirm_card.maximumHeight())
        self._confirm_anim.setEndValue(170)
        self._confirm_anim.start()
        self._set_state("waiting", title)
        _call_optional(self.overlay, ("show_confirm",), summary)

    def _hide_confirm(self) -> None:
        self._pending_confirm = None
        self._confirm_anim.stop()
        self._confirm_anim.setStartValue(self._confirm_card.height())
        self._confirm_anim.setEndValue(0)
        self._confirm_anim.start()
        _call_optional(self.overlay, ("hide_confirm",))

    def _on_confirm_anim_finished(self) -> None:
        if self._pending_confirm is None and self._confirm_card.maximumHeight() == 0:
            self._confirm_card.setVisible(False)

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

    # ----------------------------------------------------------- Brain Lifecycle

    def warm_provider_async(self) -> None:
        provider = self.settings.provider
        base_url = self.settings.base_url

        def _worker() -> None:
            ok, ms = warm_provider_origin(provider, base_url=base_url, timeout=3.0)
            if ok and ms > 0 and not self._closing:
                self._events.put(GuiEvent("provider.warmed", {"ms": ms, "provider": provider}))

        threading.Thread(target=_worker, name="freefall-qt-warm-origin", daemon=True).start()

    def start_brain_async(self) -> None:
        self._set_state("connecting", f"Starting {self.settings.provider}…")
        threading.Thread(target=self._start_brain_worker, name="freefall-qt-brain-start", daemon=True).start()

    def _start_brain_worker(self) -> None:
        if self._closing:
            return
        try:
            self.brain.update_settings(self.settings)
            self.brain.start(wait_timeout=8.0)
        except Exception as exc:
            self._events.put(GuiEvent("brain.error", {"message": redact(str(exc))}))
            return
        if self._closing:
            return
        self.ws.update_config(
            url=self.brain.ws_url,
            owner_token=self.brain.owner_token,
            mode=self.settings.mode,
            confirm_risky=False if self.settings.turbo_mode else self.settings.confirm_risky,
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
            if self._closing:
                return
            self.ws.update_config(
                url=self.brain.ws_url,
                owner_token=self.brain.owner_token,
                mode=self.settings.mode,
                confirm_risky=False if self.settings.turbo_mode else self.settings.confirm_risky,
            )
            self.ws.start()

        threading.Thread(target=_worker, name="freefall-qt-brain-restart", daemon=True).start()

    def _apply_behavior(self, new_settings: GuiSettings) -> None:
        self.settings = new_settings.normalized()
        if not self.settings.turbo_mode:
            self._pre_turbo_confirm_risky = self.settings.confirm_risky
        self._overlay_btn.setText("Overlay: ON" if self.settings.overlay_enabled else "Overlay: OFF")
        self._set_style_prop(self._overlay_btn, "active", bool(self.settings.overlay_enabled))
        _call_optional(self.overlay, ("set_visible",), self.settings.overlay_enabled)
        _call_optional(self.overlay, ("set_exclude_from_capture",), self.settings.exclude_from_capture)
        set_exclude_from_capture(self, self.settings.exclude_from_capture)
        self.ws.update_config(
            mode=self.settings.mode,
            confirm_risky=False if self.settings.turbo_mode else self.settings.confirm_risky,
            speak_replies=self.settings.speak_replies,
        )
        self.tts.set_enabled(self.settings.speak_replies)
        self._refresh_mode_bar()
        if self.settings.hotkey_enabled:
            self.hotkey.start()
        else:
            self.hotkey.stop()

    def open_settings(self, initial_tab: int = 0) -> QtSettingsDialog:
        dlg = QtSettingsDialog(
            self,
            self.settings,
            self.key_store,
            self.brain,
            on_save_and_restart=self._restart_brain_with_settings,
            on_apply_behavior=self._apply_behavior,
            initial_tab=initial_tab,
        )
        dlg.exec()
        return dlg

    def create_settings_dialog(self, initial_tab: int = 0) -> QtSettingsDialog:
        """Create a ``QtSettingsDialog`` instance without blocking in ``exec()``."""
        return QtSettingsDialog(
            self,
            self.settings,
            self.key_store,
            self.brain,
            on_save_and_restart=self._restart_brain_with_settings,
            on_apply_behavior=self._apply_behavior,
            initial_tab=initial_tab,
        )

    def _bring_to_front(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def toggle_window_visibility(self) -> None:
        if not self.isVisible() or self.isMinimized():
            self._bring_to_front()
        else:
            self.hide_to_tray()

    # ----------------------------------------------------------- Protocol Events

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
        elif k == "cursor.event":
            action = str(p.get("action") or "")
            x = p.get("x")
            y = p.get("y")
            label = str(p.get("label") or "")
            ok = bool(p.get("ok", True))
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                if hasattr(self, "_cursor_pos_lbl"):
                    self._cursor_pos_lbl.setText(f"X: {int(round(x))}  Y: {int(round(y))}")
                if self.overlay is not None:
                    try:
                        _call_optional(self.overlay, ("set_target",), float(x), float(y), label=label or "Cursor")
                        if action in ("click", "right_click", "double_click", "scroll"):
                            color_map = {
                                "click": Palette.LANDED,
                                "right_click": Palette.HOLD,
                                "double_click": Palette.CANOPY,
                                "scroll": Palette.SKY,
                            }
                            _call_optional(
                                self.overlay,
                                ("add_ripple",),
                                float(x),
                                float(y),
                                color=color_map.get(action, Palette.SKY),
                            )
                    except Exception:
                        pass
            if action != "toggle":
                self._append_step(
                    f"cmd [cursor]: {label or action}" + ("" if ok else f" ({p.get('detail') or 'failed'})"),
                    kind="cmd" if ok else "error",
                )
        elif k == "bg.snapshot":
            snap = p.get("snapshot")
            if isinstance(snap, BackgroundSnapshot):
                self._render_bg_snapshot(snap)
        elif k == "bg.action":
            res = p.get("result")
            snap = p.get("snapshot")
            if isinstance(snap, BackgroundSnapshot):
                self._render_bg_snapshot(snap)
            if isinstance(res, NonDisplayResult):
                self._append_step(
                    f"🫥 [bg]: {res.summary}",
                    kind="instant" if res.ok else ("info" if res.protected else "error"),
                )
                if res.ok:
                    self._show_answer(f"{res.summary}\n{res.detail}".strip())
                elif res.protected:
                    self._show_error(res.summary)
        elif k == "bg.event":
            pass
        elif k == "folder.analyzed":
            if p.get("ok"):
                md = str(p.get("markdown") or "")
                self._show_answer(md)
                self._append_step(f"📁 Folder analysis ready: {p.get('path')}", kind="instant")
            else:
                self._show_error(f"Folder analysis failed: {p.get('error')}")
        elif k == "provider.warmed":
            ms = p.get("ms")
            if isinstance(ms, (int, float)) and self._last_latency_ms is None:
                self._latency_lbl.setText(f"warm {ms:.0f} ms")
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
            self._now_task_lbl.setText(msg[:96])
            self._elapsed_lbl.setText(_format_elapsed(elapsed_ms))
            self._append_step(msg + (f" ({detail})" if detail else ""), kind="instant" if ok else "error")
            if ok:
                self._show_error("")
                self._show_answer(f"{msg}\n{detail}".strip())
                self._set_state("done", badge)
            else:
                self._show_error(msg)
                self._set_state("error", "Instant action failed")
            if hasattr(self, "overlay") and self.overlay is not None:
                try:
                    _call_optional(self.overlay, ("set_caption",), msg, kind="say" if ok else "error")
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
                    self._append_step(
                        "Live skipped: 'whisper-local' keeps voice local (switch STT off or press Live again to stream)"
                    )
                else:
                    self.ws.set_live(True, speak=self.settings.speak_replies)
            cap_ok, cap_msg = self.screen_capture.start()
            if not cap_ok:
                self._append_step(f"screen capture unavailable: {cap_msg}")
            self._drain_llm_queue()
        elif k == "brain.error":
            msg = str(p.get("message") or "Brain failed to start")
            self._set_state("error", "Brain error")
            self._show_error(msg)
            self._append_step(f"brain error: {msg}", kind="error")
        elif k == "brain.exit":
            if not self._closing:
                self._set_state("offline", f"Brain exited (code={p.get('code')})")
        elif k == "computer.label.updated":
            label = str(p.get("label") or "")
            detail = str(p.get("detail") or "")
            bstate = buddy_state_from_label(label)
            if bstate == "listening" and (not self.mic_capture.running or self._active_llm_task is not None):
                bstate = "working" if self._active_llm_task is not None else "ready"
            self._set_state(bstate, detail or label)
            if label:
                self._append_step(f"status: {label}" + (f" — {detail}" if detail else ""))
        elif k == "cmd.failed":
            err = str(p.get("error") or "command failed")
            self._append_step(f"cmd failed: {err}", kind="error")
        elif k == "computer.commands":
            for cmd in p.get("cmds") or []:
                if isinstance(cmd, dict):
                    line = str(cmd.get("line") or "")
                    mode = str(cmd.get("mode") or "")
                    self._append_step(f"cmd [{mode}]: {line}", kind="cmd")
        elif k == "caption":
            text = str(p.get("text") or "")
            kind = str(p.get("kind") or "say")
            if text and hasattr(self, "overlay") and self.overlay is not None:
                try:
                    _call_optional(self.overlay, ("set_caption",), text, kind=kind)
                except Exception:
                    pass
        elif k == "ripple":
            x, y = p.get("x"), p.get("y")
            if isinstance(x, (int, float)) and isinstance(y, (int, float)) and self.overlay is not None:
                try:
                    _call_optional(self.overlay, ("add_ripple",), float(x), float(y), color=p.get("color"))
                except Exception:
                    pass
        elif k == "target":
            x, y = p.get("x"), p.get("y")
            if isinstance(x, (int, float)) and isinstance(y, (int, float)) and self.overlay is not None:
                try:
                    _call_optional(self.overlay, ("set_target",), float(x), float(y), label=str(p.get("label") or ""))
                except Exception:
                    pass
        elif k == "draw.item":
            if self.overlay is not None:
                try:
                    if str(p.get("kind") or "") == "clear":
                        _call_optional(self.overlay, ("clear_draws",))
                    else:
                        _call_optional(self.overlay, ("add_draw",), **p)
                except Exception:
                    pass
        elif k == "say.partial":
            text = str(p.get("text") or "")
            if p.get("withdrawn"):
                self._show_answer("")
            elif text:
                self._show_answer(text)
                if self.overlay is not None:
                    try:
                        _call_optional(self.overlay, ("set_caption",), text, kind="say")
                    except Exception:
                        pass
        elif k == "voice.out":
            lvl = p.get("level")
            if isinstance(lvl, (int, float)) and hasattr(self, "_waveform"):
                self._waveform.set_level(float(lvl))
        elif k == "say":
            text = str(p.get("text") or "")
            if text:
                self._show_answer(text)
                self._append_step(f"say: {text}", kind="live_agent")
                if self.settings.speak_replies and not self.settings.live_enabled:
                    self.tts.speak(text)
                if self.overlay is not None:
                    try:
                        _call_optional(self.overlay, ("set_caption",), text, kind="say")
                    except Exception:
                        pass
        elif k == "confirm.request":
            cid = str(p.get("confirm_id") or "")
            summary = str(p.get("summary") or "Approve this action?")
            if self.settings.turbo_mode and cid:
                self.ws.send_confirm(cid, True)
                self._append_step(f"⚡ turbo auto-approved: {summary}", kind="instant")
            else:
                self._show_confirm("confirm", cid, summary)
        elif k == "drive.request":
            rid = str(p.get("request_id") or "")
            summary = str(p.get("summary") or "Allow Drive control for this task?")
            if self.settings.turbo_mode and rid:
                self.ws.send_drive_reply(rid, True)
                self._append_step(f"⚡ turbo auto-approved Drive: {summary}", kind="instant")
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
                    self._now_task_lbl.setText(title[:90])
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
                self._latency_lbl.setText(f"{inf:.0f} ms")
        elif k == "live.state":
            on = bool(p.get("on"))
            err = p.get("error")
            if err:
                self._append_step(f"live error: {err}", kind="error")
                self._show_error(f"Live: {err}")
                self.settings.live_enabled = False
                self._refresh_mode_bar()
            else:
                self._append_step(f"live {'on' if on else 'off'}")
        elif k == "live.transcript":
            role = str(p.get("role") or "agent")
            text = str(p.get("text") or "")
            if text:
                self._append_step(
                    f"live [{role}]: {text}",
                    kind="live_user" if role == "user" else "live_agent",
                )
                if role == "user" and p.get("final", True):
                    self._maybe_run_live_fast_action(text)
                elif role == "agent":
                    self._show_answer(text)
                if self.overlay is not None:
                    try:
                        _call_optional(
                            self.overlay,
                            ("set_caption",),
                            text,
                            kind="hear" if role == "user" else "say",
                        )
                    except Exception:
                        pass
        elif k == "ink.draw":
            shape = p.get("shape")
            if shape:
                self._append_step(f"ink: {shape}")
                if self.overlay is not None and not p.get("_drawn"):
                    try:
                        if str(shape).strip().lower() == "clear":
                            _call_optional(self.overlay, ("clear_draws",))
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
                            _call_optional(self.overlay, ("add_draw",), **kw)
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
            self._append_step(f"error: {msg}", kind="error")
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
        try:
            self._frame_timer.stop()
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
            if getattr(self, "_cursor_unsub", None) is not None:
                self._cursor_unsub()
                self._cursor_unsub = None
        except Exception:
            pass
        try:
            if getattr(self, "_non_display_unsub", None) is not None:
                self._non_display_unsub()
                self._non_display_unsub = None
        except Exception:
            pass
        try:
            self._task_pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        try:
            self.tts.close()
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
            _call_optional(self.overlay, ("destroy", "close"))
        except Exception:
            pass
        if self.tray_icon is not None:
            try:
                self.tray_icon.hide()
            except Exception:
                pass


# --------------------------------------------------------------- Entry Points

def launch_qt_gui() -> int:
    """Enable Win32 DPI awareness, construct ``QApplication``, and run SkyBlitz."""
    app = QApplication.instance()
    if app is None:
        try:
            enable_dpi_awareness()
        except Exception:
            pass
        app = QApplication(sys.argv)
    app.setApplicationName("SkyBlitz")
    app.setWindowIcon(create_app_icon())
    win = QtFreefallApp()
    app.aboutToQuit.connect(win.shutdown)
    win.show()
    return int(app.exec())


def main() -> int:
    return launch_qt_gui()


__all__ = ["QtFreefallApp", "QtSettingsDialog", "launch_qt_gui", "main"]


if __name__ == "__main__":
    raise SystemExit(main())
