"""SkyBlitz PySide6 dark-glassmorphic stylesheet, animated widgets, and Win32 helpers.

Matches SkyBlitz's ``Theme.swift`` / ``Palette`` design tokens and runs smoothly
at 60 FPS with anti-aliased ``QPainter`` vector rendering.
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, QPointF, QRectF, QSize, QTimer
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget


class QtPalette:
    """Core SkyBlitz color tokens (midnight obsidian glass & electric accents)."""

    # Surfaces
    BG = "#07090F"
    CARD = "#0E131F"
    ELEVATED = "#151C2C"
    SURFACE_HOVER = "#1C263B"
    INPUT = "#0A0E17"
    BORDER = "#1F2940"
    BORDER_STRONG = "#2E3D5E"

    # Brand & semantic accents
    CANOPY = "#FF6233"
    CANOPY_HOVER = "#FF7E57"
    CANOPY_DEEP = "#E04819"
    SKY = "#38BDF8"
    SKY_SOFT = "#0D2438"
    HOLD = "#F59E0B"
    LANDED = "#10B981"
    CUTAWAY = "#F43F5E"

    # Typography
    TEXT = "#F8FAFC"
    TEXT_SECONDARY = "#94A3B8"
    TEXT_MUTED = "#64748B"


@dataclass(frozen=True)
class _StateVisual:
    key: str
    label: str
    accent: str
    glow: str
    pill_bg: str
    drop_hi: str
    drop_lo: str


_STATE_VISUALS: dict[str, _StateVisual] = {
    "idle": _StateVisual("idle", "Ready", QtPalette.LANDED, QtPalette.LANDED, "#0C2520", QtPalette.CANOPY_HOVER, QtPalette.CANOPY_DEEP),
    "ready": _StateVisual("ready", "Ready", QtPalette.LANDED, QtPalette.LANDED, "#0C2520", QtPalette.CANOPY_HOVER, QtPalette.CANOPY_DEEP),
    "connecting": _StateVisual("connecting", "Connecting", QtPalette.SKY, QtPalette.SKY, "#0D2336", "#7DD3FC", "#0284C7"),
    "listening": _StateVisual("listening", "Listening", QtPalette.SKY, QtPalette.SKY, "#0D2336", "#7DD3FC", "#0284C7"),
    "thinking": _StateVisual("thinking", "Thinking", QtPalette.CANOPY_HOVER, QtPalette.CANOPY, "#281512", QtPalette.CANOPY_HOVER, QtPalette.CANOPY_DEEP),
    "working": _StateVisual("working", "Working", QtPalette.CANOPY, QtPalette.CANOPY, "#281512", QtPalette.CANOPY_HOVER, QtPalette.CANOPY_DEEP),
    "waiting": _StateVisual("waiting", "Waiting", QtPalette.HOLD, QtPalette.HOLD, "#271C0B", "#FBBF24", "#D97706"),
    "paused": _StateVisual("paused", "Paused", QtPalette.HOLD, QtPalette.HOLD, "#271C0B", "#F59E0B", "#B45309"),
    "done": _StateVisual("done", "Done", QtPalette.LANDED, QtPalette.LANDED, "#0C2520", "#34D399", "#059669"),
    "error": _StateVisual("error", "Error", QtPalette.CUTAWAY, QtPalette.CUTAWAY, "#2B111B", "#FB7185", "#BE123C"),
    "offline": _StateVisual("offline", "Offline", QtPalette.TEXT_MUTED, QtPalette.TEXT_MUTED, QtPalette.ELEVATED, "#64748B", "#334155"),
}

_STATE_ALIASES: dict[str, str] = {
    "waiting for you": "waiting",
    "connected": "ready",
    "active": "working",
}


def normalize_state(state: str | None) -> str:
    """Normalize an incoming status string into a known BuddyState key."""
    if not state:
        return "idle"
    key = state.strip().lower()
    key = _STATE_ALIASES.get(key, key)
    return key if key in _STATE_VISUALS else "idle"


def _state_visual(state: str | None) -> _StateVisual:
    return _STATE_VISUALS[normalize_state(state)]


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _lerp_color(c1: QColor, c2: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        round(_lerp(c1.red(), c2.red(), t)),
        round(_lerp(c1.green(), c2.green(), t)),
        round(_lerp(c1.blue(), c2.blue(), t)),
        round(_lerp(c1.alpha(), c2.alpha(), t)),
    )


def _with_alpha(color: str | QColor, alpha: int) -> QColor:
    c = QColor(color)
    c.setAlpha(max(0, min(255, alpha)))
    return c


_ASSETS_DIR = Path(__file__).resolve().parent / "assets"


@cache
def _load_logo_pixmap() -> QPixmap | None:
    """Load the SkyBlitz emblem PNG if present in gui/assets/."""
    for name in ("skyblitz_logo.png", "skyblitz_badge.png"):
        path = _ASSETS_DIR / name
        if path.is_file():
            pm = QPixmap(str(path))
            if not pm.isNull():
                return pm
    return None


def create_app_icon() -> QIcon:
    """Return the multi-resolution SkyBlitz window/taskbar icon."""
    ico = _ASSETS_DIR / "skyblitz_icon.ico"
    if ico.is_file():
        icon = QIcon(str(ico))
        if not icon.isNull():
            return icon
    pm = _load_logo_pixmap()
    if pm is not None:
        return QIcon(pm)
    return create_tray_icon("ready")


def _build_teardrop_path(cx: float, cy: float, radius: float) -> QPainterPath:
    """Construct SkyBlitz's classic teardrop silhouette centered near ``(cx, cy)``."""
    top_y = cy - radius * 1.12
    bot_y = cy + radius * 0.96
    waist_y = cy + radius * 0.24
    half_w = radius * 0.88

    path = QPainterPath()
    path.moveTo(cx, top_y)
    path.cubicTo(
        cx + radius * 0.30,
        top_y + radius * 0.50,
        cx + half_w,
        waist_y - radius * 0.38,
        cx + half_w,
        waist_y,
    )
    path.cubicTo(
        cx + half_w,
        waist_y + radius * 0.46,
        cx + radius * 0.48,
        bot_y,
        cx,
        bot_y,
    )
    path.cubicTo(
        cx - radius * 0.48,
        bot_y,
        cx - half_w,
        waist_y + radius * 0.46,
        cx - half_w,
        waist_y,
    )
    path.cubicTo(
        cx - half_w,
        waist_y - radius * 0.38,
        cx - radius * 0.30,
        top_y + radius * 0.50,
        cx,
        top_y,
    )
    path.closeSubpath()
    return path


QT_STYLESHEET = f"""
/* Global Base */
QWidget {{
    background-color: {QtPalette.BG};
    color: {QtPalette.TEXT};
    font-family: "Segoe UI Variable Text", "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
    selection-background-color: rgba(56, 189, 248, 82);
    selection-color: {QtPalette.TEXT};
}}

QMainWindow, QDialog, QMessageBox {{
    background-color: {QtPalette.BG};
}}

/* Glassmorphic Cards & Containers */
#GlassCard {{
    background-color: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 rgba(21, 28, 44, 215),
        stop: 1 rgba(14, 19, 31, 238)
    );
    border: 1px solid {QtPalette.BORDER};
    border-radius: 16px;
}}

#GlassCard[elevated="true"] {{
    background-color: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 rgba(30, 40, 62, 242),
        stop: 1 rgba(21, 28, 44, 245)
    );
    border: 1px solid {QtPalette.BORDER_STRONG};
    border-radius: 16px;
}}

QFrame[card="true"] {{
    background-color: {QtPalette.CARD};
    border: 1px solid {QtPalette.BORDER};
    border-radius: 16px;
}}

QGroupBox {{
    background-color: {QtPalette.CARD};
    border: 1px solid {QtPalette.BORDER};
    border-radius: 14px;
    margin-top: 14px;
    padding: 14px 12px 12px 12px;
    font-weight: 600;
    color: {QtPalette.TEXT};
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 14px;
    padding: 2px 9px;
    background-color: {QtPalette.ELEVATED};
    border: 1px solid {QtPalette.BORDER};
    border-radius: 7px;
    color: {QtPalette.TEXT_SECONDARY};
    font-size: 11px;
    font-weight: 600;
}}

/* Typography */
QLabel {{
    background-color: transparent;
    color: {QtPalette.TEXT};
}}

QLabel[role="secondary"] {{
    color: {QtPalette.TEXT_SECONDARY};
}}

QLabel[role="muted"] {{
    color: {QtPalette.TEXT_MUTED};
    font-size: 12px;
}}

QLabel[role="title"] {{
    font-size: 17px;
    font-weight: 700;
    color: {QtPalette.TEXT};
}}

QLabel[role="heading"] {{
    font-size: 14px;
    font-weight: 600;
    color: {QtPalette.TEXT};
}}

/* Pills */
*[pill="true"] {{
    border-radius: 16px;
    padding: 4px 13px;
    background-color: {QtPalette.ELEVATED};
    border: 1px solid {QtPalette.BORDER_STRONG};
}}

/* Modern Pill & Glass Buttons */
QPushButton {{
    background-color: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 #192236,
        stop: 1 {QtPalette.ELEVATED}
    );
    color: {QtPalette.TEXT};
    border: 1px solid {QtPalette.BORDER_STRONG};
    border-radius: 15px;
    padding: 7px 16px;
    font-weight: 600;
}}

QPushButton:hover {{
    background-color: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 #222F4A,
        stop: 1 {QtPalette.SURFACE_HOVER}
    );
    border-color: rgba(56, 189, 248, 125);
}}

QPushButton:pressed {{
    background-color: {QtPalette.INPUT};
    border-color: {QtPalette.SKY};
}}

QPushButton:disabled {{
    background-color: {QtPalette.CARD};
    color: {QtPalette.TEXT_MUTED};
    border-color: {QtPalette.BORDER};
}}

QPushButton[variant="primary"], QPushButton#PrimaryButton {{
    background-color: qlineargradient(
        x1: 0, y1: 0, x2: 1, y2: 1,
        stop: 0 {QtPalette.CANOPY_HOVER},
        stop: 1 {QtPalette.CANOPY}
    );
    color: #FFFFFF;
    border: 1px solid rgba(255, 178, 152, 125);
    border-radius: 15px;
    font-weight: 700;
}}

QPushButton[variant="primary"]:hover, QPushButton#PrimaryButton:hover {{
    background-color: qlineargradient(
        x1: 0, y1: 0, x2: 1, y2: 1,
        stop: 0 #FF9470,
        stop: 1 {QtPalette.CANOPY_HOVER}
    );
    border-color: rgba(255, 214, 200, 160);
}}

QPushButton[variant="primary"]:pressed, QPushButton#PrimaryButton:pressed {{
    background-color: {QtPalette.CANOPY_DEEP};
    border-color: {QtPalette.CANOPY_DEEP};
}}

QPushButton[variant="sky"] {{
    background-color: rgba(56, 189, 248, 28);
    color: {QtPalette.SKY};
    border: 1px solid rgba(56, 189, 248, 115);
}}

QPushButton[variant="sky"]:hover {{
    background-color: rgba(56, 189, 248, 52);
    color: {QtPalette.TEXT};
    border-color: {QtPalette.SKY};
}}

QPushButton[variant="ghost"] {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 14px;
    color: {QtPalette.TEXT_SECONDARY};
}}

QPushButton[variant="ghost"]:hover {{
    background-color: rgba(255, 255, 255, 14);
    color: {QtPalette.TEXT};
    border-color: {QtPalette.BORDER};
}}

QPushButton[variant="ghost"]:pressed {{
    background-color: rgba(255, 255, 255, 22);
}}

QPushButton[variant="danger"] {{
    background-color: rgba(244, 63, 94, 34);
    color: #FDA4AF;
    border: 1px solid rgba(244, 63, 94, 125);
}}

QPushButton[variant="danger"]:hover {{
    background-color: {QtPalette.CUTAWAY};
    color: #FFFFFF;
    border-color: #FB7185;
}}

QPushButton[variant="danger"]:pressed {{
    background-color: #BE123C;
}}

QPushButton[pill="true"] {{
    border-radius: 16px;
    padding: 6px 16px;
}}

QToolButton {{
    background-color: transparent;
    color: {QtPalette.TEXT_SECONDARY};
    border: 1px solid transparent;
    border-radius: 10px;
    padding: 5px 8px;
}}

QToolButton:hover {{
    background-color: {QtPalette.SURFACE_HOVER};
    color: {QtPalette.TEXT};
    border-color: {QtPalette.BORDER};
}}

/* Inputs */
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox {{
    background-color: {QtPalette.INPUT};
    color: {QtPalette.TEXT};
    border: 1px solid {QtPalette.BORDER};
    border-radius: 11px;
    padding: 8px 12px;
    selection-background-color: rgba(56, 189, 248, 82);
    selection-color: {QtPalette.TEXT};
}}

QLineEdit:hover, QTextEdit:hover, QPlainTextEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    border-color: {QtPalette.BORDER_STRONG};
    background-color: #0C111C;
}}

QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 1px solid {QtPalette.SKY};
    background-color: #0E1523;
}}

QLineEdit:disabled, QTextEdit:disabled, QPlainTextEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    color: {QtPalette.TEXT_MUTED};
    background-color: {QtPalette.BG};
    border-color: #161E30;
}}

QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    width: 18px;
    border: none;
    background: transparent;
    margin-right: 4px;
}}

QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    width: 0px;
    height: 0px;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-bottom: 5px solid {QtPalette.TEXT_SECONDARY};
}}

QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    width: 0px;
    height: 0px;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid {QtPalette.TEXT_SECONDARY};
}}

/* ComboBox */
QComboBox {{
    background-color: {QtPalette.INPUT};
    color: {QtPalette.TEXT};
    border: 1px solid {QtPalette.BORDER};
    border-radius: 11px;
    padding: 7px 30px 7px 12px;
    min-height: 20px;
}}

QComboBox:hover {{
    border-color: {QtPalette.BORDER_STRONG};
    background-color: #0C111C;
}}

QComboBox:focus, QComboBox:on {{
    border-color: {QtPalette.SKY};
    background-color: #0E1523;
}}

QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 26px;
    border: none;
    background: transparent;
}}

QComboBox::down-arrow {{
    width: 0px;
    height: 0px;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid {QtPalette.TEXT_SECONDARY};
    margin-right: 10px;
}}

QComboBox QAbstractItemView {{
    background-color: {QtPalette.ELEVATED};
    color: {QtPalette.TEXT};
    border: 1px solid {QtPalette.BORDER_STRONG};
    border-radius: 12px;
    padding: 6px;
    outline: none;
    selection-background-color: rgba(56, 189, 248, 48);
    selection-color: {QtPalette.TEXT};
}}

/* CheckBox & RadioButton */
QCheckBox, QRadioButton {{
    spacing: 9px;
    color: {QtPalette.TEXT};
    background-color: transparent;
}}

QCheckBox:disabled, QRadioButton:disabled {{
    color: {QtPalette.TEXT_MUTED};
}}

QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border-radius: 6px;
    border: 1px solid {QtPalette.BORDER_STRONG};
    background-color: {QtPalette.INPUT};
}}

QCheckBox::indicator:hover {{
    border-color: {QtPalette.SKY};
}}

QCheckBox::indicator:checked {{
    background-color: {QtPalette.CANOPY};
    border-color: {QtPalette.CANOPY_HOVER};
}}

QCheckBox::indicator:checked:hover {{
    background-color: {QtPalette.CANOPY_HOVER};
}}

QRadioButton::indicator {{
    width: 17px;
    height: 17px;
    border-radius: 9px;
    border: 1px solid {QtPalette.BORDER_STRONG};
    background-color: {QtPalette.INPUT};
}}

QRadioButton::indicator:hover {{
    border-color: {QtPalette.SKY};
}}

QRadioButton::indicator:checked {{
    background-color: {QtPalette.SKY};
    border: 4px solid {QtPalette.ELEVATED};
}}

/* Sleek Tab Bars */
QTabWidget::pane {{
    background-color: {QtPalette.CARD};
    border: 1px solid {QtPalette.BORDER};
    border-radius: 16px;
    top: -1px;
    padding: 10px;
}}

QTabBar {{
    background-color: transparent;
    qproperty-drawBase: 0;
}}

QTabBar::tab {{
    background-color: transparent;
    color: {QtPalette.TEXT_SECONDARY};
    border: 1px solid transparent;
    border-radius: 12px;
    padding: 8px 16px;
    margin: 0px 6px 8px 0px;
    font-weight: 500;
}}

QTabBar::tab:hover {{
    color: {QtPalette.TEXT};
    background-color: rgba(56, 189, 248, 18);
    border-color: rgba(56, 189, 248, 45);
}}

QTabBar::tab:selected {{
    background-color: qlineargradient(
        x1: 0, y1: 0, x2: 0, y2: 1,
        stop: 0 #1B253B,
        stop: 1 {QtPalette.ELEVATED}
    );
    color: {QtPalette.TEXT};
    border: 1px solid rgba(56, 189, 248, 110);
    font-weight: 600;
}}

/* Lists, ScrollAreas, Progress & Splitters */
QScrollArea {{
    background-color: transparent;
    border: none;
}}

QAbstractScrollArea::corner {{
    background: transparent;
    border: none;
}}

QListWidget {{
    background-color: {QtPalette.INPUT};
    color: {QtPalette.TEXT};
    border: 1px solid {QtPalette.BORDER};
    border-radius: 12px;
    padding: 6px;
    outline: none;
}}

QListWidget::item {{
    border-radius: 8px;
    padding: 7px 10px;
    margin: 1px 0px;
}}

QListWidget::item:hover {{
    background-color: rgba(255, 255, 255, 12);
}}

QListWidget::item:selected {{
    background-color: rgba(56, 189, 248, 40);
    color: {QtPalette.TEXT};
    border: 1px solid rgba(56, 189, 248, 95);
}}

QProgressBar {{
    background-color: {QtPalette.INPUT};
    border: 1px solid {QtPalette.BORDER};
    border-radius: 4px;
    min-height: 7px;
    max-height: 7px;
    text-align: center;
    color: transparent;
}}

QProgressBar::chunk {{
    background-color: qlineargradient(
        x1: 0, y1: 0, x2: 1, y2: 0,
        stop: 0 {QtPalette.SKY},
        stop: 1 {QtPalette.CANOPY}
    );
    border-radius: 3px;
}}

QSplitter::handle {{
    background-color: {QtPalette.BORDER};
    border-radius: 1px;
}}

QSplitter::handle:hover {{
    background-color: {QtPalette.SKY};
}}

/* Clean ScrollBars */
QScrollBar:vertical {{
    background: transparent;
    width: 7px;
    margin: 4px 1px 4px 1px;
}}

QScrollBar::handle:vertical {{
    background: rgba(148, 163, 184, 65);
    border-radius: 3px;
    min-height: 32px;
}}

QScrollBar::handle:vertical:hover {{
    background: rgba(56, 189, 248, 145);
}}

QScrollBar::handle:vertical:pressed {{
    background: {QtPalette.SKY};
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 7px;
    margin: 1px 4px 1px 4px;
}}

QScrollBar::handle:horizontal {{
    background: rgba(148, 163, 184, 65);
    border-radius: 3px;
    min-width: 32px;
}}

QScrollBar::handle:horizontal:hover {{
    background: rgba(56, 189, 248, 145);
}}

QScrollBar::handle:horizontal:pressed {{
    background: {QtPalette.SKY};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    border: none;
    width: 0px;
    height: 0px;
}}

/* Tooltips & Menus */
QToolTip {{
    background-color: {QtPalette.ELEVATED};
    color: {QtPalette.TEXT};
    border: 1px solid {QtPalette.BORDER_STRONG};
    border-radius: 9px;
    padding: 6px 10px;
}}

QMenu {{
    background-color: {QtPalette.ELEVATED};
    color: {QtPalette.TEXT};
    border: 1px solid {QtPalette.BORDER_STRONG};
    border-radius: 12px;
    padding: 6px;
}}

QMenu::item {{
    padding: 7px 16px;
    border-radius: 7px;
}}

QMenu::item:selected {{
    background-color: rgba(56, 189, 248, 42);
    color: {QtPalette.TEXT};
}}

QMenu::separator {{
    height: 1px;
    background: {QtPalette.BORDER};
    margin: 4px 8px;
}}
"""


class AnimatedDropWidget(QWidget):
    """60 FPS anti-aliased SkyBlitz teardrop mascot with state-driven animations."""

    def __init__(self, size: int = 44, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._size = max(20, int(size))
        self._state = "idle"
        self._phase = 0.0
        self._state_age = 0.0

        vis = _state_visual(self._state)
        self._cur_glow = QColor(vis.glow)
        self._tgt_glow = QColor(vis.glow)
        self._cur_hi = QColor(vis.drop_hi)
        self._tgt_hi = QColor(vis.drop_hi)
        self._cur_lo = QColor(vis.drop_lo)
        self._tgt_lo = QColor(vis.drop_lo)

        self.setFixedSize(self._size, self._size)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    @property
    def state(self) -> str:
        return self._state

    def sizeHint(self) -> QSize:
        return QSize(self._size, self._size)

    def set_state(self, state: str) -> None:
        """Transition the mascot to a new BuddyState."""
        norm = normalize_state(state)
        if norm != self._state:
            self._state = norm
            self._state_age = 0.0
            vis = _state_visual(norm)
            self._tgt_glow = QColor(vis.glow)
            self._tgt_hi = QColor(vis.drop_hi)
            self._tgt_lo = QColor(vis.drop_lo)
        self.update()

    def _tick(self) -> None:
        dt = 0.016
        self._phase += dt
        self._state_age += dt
        # Smooth color transition (~150ms convergence at 60 FPS)
        self._cur_glow = _lerp_color(self._cur_glow, self._tgt_glow, 0.16)
        self._cur_hi = _lerp_color(self._cur_hi, self._tgt_hi, 0.16)
        self._cur_lo = _lerp_color(self._cur_lo, self._tgt_lo, 0.16)
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        del event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w = float(self.width())
        h = float(self.height())
        side = min(w, h)
        base_r = side * 0.27
        cx = w * 0.5
        cy = h * 0.5
        t = self._phase
        age = self._state_age
        st = self._state

        # Per-state transform adjustments
        scale = 1.0
        dx = 0.0
        dy = 0.0
        aura_alpha = 95

        if st in ("idle", "ready"):
            scale = 1.0 + 0.032 * math.sin(t * 2.1)
            dy = math.sin(t * 1.7) * (base_r * 0.09)
            aura_alpha = int(78 + 26 * math.sin(t * 2.1))
        elif st == "connecting":
            scale = 1.0 + 0.04 * math.sin(t * 4.0)
            aura_alpha = int(90 + 40 * math.sin(t * 4.0))
        elif st == "listening":
            scale = 1.02 + 0.045 * math.sin(t * 4.2)
            aura_alpha = int(105 + 45 * math.sin(t * 4.2))
        elif st in ("thinking", "working"):
            speed = 5.4 if st == "working" else 3.8
            scale = 1.0 + 0.03 * math.sin(t * speed)
            dy = math.sin(t * speed * 0.7) * (base_r * 0.05)
            aura_alpha = int(115 + 35 * math.sin(t * speed))
        elif st in ("waiting", "paused"):
            scale = 0.98 + 0.028 * math.sin(t * 2.4)
            aura_alpha = int(85 + 45 * (0.5 + 0.5 * math.sin(t * 2.4)))
        elif st == "done":
            pop = math.exp(-age * 4.5) * math.sin(age * 16.0) * 0.08
            scale = 1.02 + pop
            aura_alpha = int(120 + 30 * math.sin(t * 3.0))
        elif st == "error":
            damp = math.exp(-age * 4.2)
            dx = math.sin(age * 42.0) * (base_r * 0.24) * damp
            aura_alpha = int(145 * (0.6 + 0.4 * math.sin(t * 8.0)))
        elif st == "offline":
            scale = 0.94
            aura_alpha = 32

        center = QPointF(cx + dx, cy + dy)
        logo = _load_logo_pixmap()

        # Subtle state-colored outer glowing aura
        aura_r = min(side * 0.495, base_r * (1.82 if st != "offline" else 1.45) * scale)
        aura_grad = QRadialGradient(center, aura_r)
        aura_grad.setColorAt(0.0, _with_alpha(self._cur_glow, aura_alpha))
        aura_grad.setColorAt(0.56, _with_alpha(self._cur_glow, int(aura_alpha * 0.36)))
        aura_grad.setColorAt(1.0, _with_alpha(self._cur_glow, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(aura_grad)
        p.drawEllipse(center, aura_r, aura_r)

        if logo is not None:
            halo_r = min(side * 0.455, side * 0.425 * scale)

            # Deep obsidian glass backing behind emblem
            disc_grad = QRadialGradient(center, halo_r)
            disc_grad.setColorAt(0.0, _with_alpha(QtPalette.ELEVATED, 195 if st != "offline" else 120))
            disc_grad.setColorAt(0.78, _with_alpha(QtPalette.CARD, 175 if st != "offline" else 100))
            disc_grad.setColorAt(1.0, _with_alpha(QtPalette.BG, 80))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(disc_grad)
            p.drawEllipse(center, halo_r, halo_r)

            # Animated glowing state halo ring
            halo_speed = 4.2 if st in ("listening", "thinking", "working", "connecting") else 2.2
            halo_pulse = 0.74 + 0.26 * math.sin(t * halo_speed)
            glow_alpha = int((95 if st != "offline" else 30) * halo_pulse)
            ring_alpha = int((215 if st != "offline" else 85) * halo_pulse)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(_with_alpha(self._cur_glow, glow_alpha), max(2.4, side * 0.075)))
            p.drawEllipse(center, halo_r, halo_r)
            p.setPen(QPen(_with_alpha(self._cur_glow, ring_alpha), max(1.2, side * 0.032)))
            p.drawEllipse(center, halo_r, halo_r)

        # State background rings (listening rings / done burst)
        if st == "listening":
            for idx in range(2):
                prog = (t * 0.85 + idx * 0.5) % 1.0
                ring_r = side * (0.28 + prog * 0.19)
                ring_alpha = int((1.0 - prog) * 180)
                pen = QPen(_with_alpha(QtPalette.SKY, ring_alpha), max(1.4, base_r * 0.11))
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(center, ring_r, ring_r)
        elif st == "done":
            burst_prog = min(1.0, age * 1.4)
            if burst_prog < 1.0:
                burst_r = side * (0.28 + burst_prog * 0.19)
                burst_alpha = int((1.0 - burst_prog) * 210)
                pen = QPen(_with_alpha(QtPalette.LANDED, burst_alpha), max(1.6, base_r * 0.13))
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(center, burst_r, burst_r)

        # Rotating progress arc for thinking / working / connecting
        if st in ("thinking", "working", "connecting"):
            arc_r = side * 0.435
            arc_rect = QRectF(center.x() - arc_r, center.y() - arc_r, arc_r * 2.0, arc_r * 2.0)
            rot_deg = (t * (250.0 if st == "working" else 170.0)) % 360.0
            span_deg = 120.0 if st == "working" else 95.0

            arc_color = QColor(QtPalette.SKY if st == "connecting" else QtPalette.CANOPY_HOVER)
            arc_pen = QPen(_with_alpha(arc_color, 215), max(1.8, base_r * 0.14))
            arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(arc_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(arc_rect, int(-rot_deg * 16), int(-span_deg * 16))

            # Subtle opposing trail arc
            trail_pen = QPen(_with_alpha(arc_color, 78), max(1.2, base_r * 0.10))
            trail_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(trail_pen)
            p.drawArc(arc_rect, int(-(rot_deg + 180.0) * 16), int(-55.0 * 16))

        # SkyBlitz transparent emblem (fallback to teardrop vector ONLY if no PNG exists)
        if logo is not None:
            dpr = max(1.0, float(self.devicePixelRatioF()))
            logo_extent = min(side * 0.86, side * 0.82 * scale)
            px_side = max(1, round(logo_extent * dpr))
            scaled = logo.scaled(
                px_side,
                px_side,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            scaled.setDevicePixelRatio(dpr)
            disp_w = scaled.width() / dpr
            disp_h = scaled.height() / dpr

            p.save()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            if st == "offline":
                p.setOpacity(0.52)
            p.drawPixmap(QPointF(center.x() - disp_w * 0.5, center.y() - disp_h * 0.5), scaled)
            p.restore()
            return

        r = base_r * scale
        drop_path = _build_teardrop_path(center.x(), center.y(), r)

        body_grad = QRadialGradient(
            QPointF(center.x() - r * 0.25, center.y() - r * 0.28),
            r * 1.55,
        )
        body_grad.setColorAt(0.0, self._cur_hi)
        body_grad.setColorAt(0.65, self._cur_lo)
        body_grad.setColorAt(1.0, self._cur_lo.darker(135))

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(body_grad)
        p.drawPath(drop_path)

        if st in ("thinking", "working"):
            p.save()
            p.setClipPath(drop_path)
            sweep = ((t * 1.15) % 1.4) - 0.2
            sx = center.x() + (sweep - 0.5) * r * 2.8
            shimmer_grad = QLinearGradient(sx - r * 0.7, center.y() - r, sx + r * 0.7, center.y() + r)
            shimmer_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
            shimmer_grad.setColorAt(0.5, QColor(255, 255, 255, 110))
            shimmer_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillPath(drop_path, shimmer_grad)
            p.restore()

        rim_alpha = 70 if st == "offline" else 135
        rim_pen = QPen(QColor(255, 255, 255, rim_alpha), max(1.0, r * 0.08))
        p.setPen(rim_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(drop_path)

        p.save()
        p.translate(center.x() - r * 0.26, center.y() + r * 0.04)
        p.rotate(-22.0)
        spec_alpha = 85 if st == "offline" else 185
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, spec_alpha))
        p.drawEllipse(QRectF(-r * 0.14, -r * 0.30, r * 0.28, r * 0.54))
        p.restore()

        # Fallback state foreground glyphs
        if st in ("waiting", "paused"):
            bar_w = max(1.8, r * 0.17)
            bar_h = r * 0.56
            gap = r * 0.20
            by = center.y() + r * 0.26 - bar_h * 0.5
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 230))
            p.drawRoundedRect(QRectF(center.x() - gap - bar_w * 0.5, by, bar_w, bar_h), bar_w * 0.4, bar_w * 0.4)
            p.drawRoundedRect(QRectF(center.x() + gap - bar_w * 0.5, by, bar_w, bar_h), bar_w * 0.4, bar_w * 0.4)
        elif st == "done":
            check_pen = QPen(QColor(255, 255, 255, 240), max(1.8, r * 0.18))
            check_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            check_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(check_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            cy_c = center.y() + r * 0.26
            check = QPainterPath()
            check.moveTo(center.x() - r * 0.32, cy_c + r * 0.02)
            check.lineTo(center.x() - r * 0.08, cy_c + r * 0.25)
            check.lineTo(center.x() + r * 0.35, cy_c - r * 0.20)
            p.drawPath(check)


class VoiceWaveformWidget(QWidget):
    """60 FPS 14-bar audio visualizer with smooth state & level responsiveness."""

    _BAR_COUNT = 14

    def __init__(self, width: int = 116, height: int = 26, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._width = max(48, int(width))
        self._height = max(14, int(height))
        self._state = "idle"
        self._target_level = 0.0
        self._smooth_level = 0.0
        self._phase = 0.0
        self._bars = [0.15] * self._BAR_COUNT

        self.setFixedSize(self._width, self._height)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    @property
    def state(self) -> str:
        return self._state

    def sizeHint(self) -> QSize:
        return QSize(self._width, self._height)

    def set_state(self, state: str) -> None:
        """Set visualizer state (`idle`, `listening`, `thinking`, `working`, `offline`, etc.)."""
        self._state = normalize_state(state)
        self.update()

    def set_level(self, level: float) -> None:
        """Set normalized input/output audio level in ``[0.0, 1.0]``."""
        self._target_level = max(0.0, min(1.0, float(level)))

    def _tick(self) -> None:
        self._phase += 0.016
        self._smooth_level = _lerp(self._smooth_level, self._target_level, 0.22)
        t = self._phase
        st = self._state
        n = self._BAR_COUNT

        for i in range(n):
            # Bell-curve envelope emphasizes center bars like a voice spectrum
            pos = (i / (n - 1)) * 2.0 - 1.0
            envelope = math.exp(-pos * pos * 1.45)

            if st in ("offline", "paused"):
                target = 0.08
            elif st in ("idle", "ready"):
                wave = 0.5 + 0.5 * math.sin(t * 2.6 + i * 0.55)
                target = 0.12 + 0.14 * wave * envelope
            elif st in ("waiting", "done", "error", "connecting"):
                wave = 0.5 + 0.5 * math.sin(t * 3.4 + i * 0.65)
                target = 0.14 + 0.22 * wave * envelope
            else:
                # Energetic multi-harmonic drive for listening / thinking / working
                h1 = math.sin(t * 7.8 + i * 0.72)
                h2 = math.sin(t * 12.4 - i * 1.15)
                h3 = math.cos(t * 4.7 + i * 0.41)
                energy = 0.5 + 0.5 * (0.50 * h1 + 0.32 * h2 + 0.18 * h3)
                drive = max(0.42, min(1.0, 0.48 + self._smooth_level * 0.62))
                target = 0.16 + 0.84 * energy * envelope * drive

            self._bars[i] = _lerp(self._bars[i], target, 0.26)

        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        del event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w = float(self.width())
        h = float(self.height())
        st = self._state

        if st in ("offline", "paused"):
            line_color = _with_alpha(QtPalette.HOLD if st == "paused" else QtPalette.TEXT_MUTED, 115)
            pen = QPen(line_color, 2.0)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(4.0, h * 0.5), QPointF(w - 4.0, h * 0.5))
            return

        n = self._BAR_COUNT
        pad_x = 3.0
        usable_w = max(10.0, w - pad_x * 2.0)
        slot_w = usable_w / n
        bar_w = max(2.2, slot_w * 0.54)
        max_bar_h = max(4.0, h - 4.0)

        # Horizontal Canopy -> Sky gradient across bars when active
        if st in ("listening", "thinking", "working"):
            grad = QLinearGradient(pad_x, 0.0, w - pad_x, 0.0)
            grad.setColorAt(0.0, QColor(QtPalette.CANOPY))
            grad.setColorAt(0.55, QColor(QtPalette.CANOPY_HOVER))
            grad.setColorAt(1.0, QColor(QtPalette.SKY))
            brush: QtGui.QBrush | QColor = grad
        else:
            vis = _state_visual(st)
            brush = _with_alpha(vis.accent, 175 if st in ("idle", "ready") else 210)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(brush)

        for i, amp in enumerate(self._bars):
            bh = max(3.0, amp * max_bar_h)
            bx = pad_x + i * slot_w + (slot_w - bar_w) * 0.5
            by = (h - bh) * 0.5
            p.drawRoundedRect(QRectF(bx, by, bar_w, bh), bar_w * 0.5, bar_w * 0.5)


class PulsingDot(QWidget):
    """Smoothly color-interpolating status indicator dot with breathing glow."""

    def __init__(self, size: int = 12, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._size = max(8, int(size))
        self._state = "idle"
        self._phase = 0.0
        vis = _state_visual(self._state)
        self._cur_color = QColor(vis.accent)
        self._tgt_color = QColor(vis.accent)

        self.setFixedSize(self._size, self._size)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def sizeHint(self) -> QSize:
        return QSize(self._size, self._size)

    def set_state(self, state: str) -> None:
        self._state = normalize_state(state)
        self._tgt_color = QColor(_state_visual(self._state).accent)
        self.update()

    def _tick(self) -> None:
        self._phase += 0.016
        self._cur_color = _lerp_color(self._cur_color, self._tgt_color, 0.14)
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        del event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        cx = self.width() * 0.5
        cy = self.height() * 0.5
        center = QPointF(cx, cy)
        core_r = min(cx, cy) * 0.52

        if self._state == "offline":
            pulse = 0.25
        elif self._state in ("listening", "thinking", "working", "error"):
            pulse = 0.5 + 0.5 * math.sin(self._phase * 5.0)
        else:
            pulse = 0.5 + 0.5 * math.sin(self._phase * 2.3)

        halo_r = core_r * (1.55 + 0.45 * pulse)
        halo_grad = QRadialGradient(center, halo_r)
        halo_grad.setColorAt(0.0, _with_alpha(self._cur_color, int(130 * (0.45 + 0.55 * pulse))))
        halo_grad.setColorAt(1.0, _with_alpha(self._cur_color, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo_grad)
        p.drawEllipse(center, halo_r, halo_r)

        p.setBrush(self._cur_color)
        p.drawEllipse(center, core_r, core_r)


class StatusPillWidget(QFrame):
    """Compact rounded status pill (``border-radius: 13px``) with animated dot and label."""

    def __init__(self, state: str = "ready", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = normalize_state(state)
        self._custom_text: str | None = None

        vis = _state_visual(self._state)
        self._cur_bg = QColor(vis.pill_bg)
        self._tgt_bg = QColor(vis.pill_bg)
        self._cur_border = _with_alpha(vis.accent, 115)
        self._tgt_border = _with_alpha(vis.accent, 115)

        self.setFixedHeight(26)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Maximum, QtWidgets.QSizePolicy.Policy.Fixed)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 2, 11, 2)
        layout.setSpacing(6)

        self.dot = PulsingDot(size=12, parent=self)
        self.label = QLabel(vis.label, self)
        self.label.setStyleSheet(
            f"background: transparent; color: {QtPalette.TEXT}; font-size: 12px; font-weight: 600;"
        )

        layout.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.label, 0, Qt.AlignmentFlag.AlignVCenter)

        self._transition_timer = QTimer(self)
        self._transition_timer.setInterval(16)
        self._transition_timer.timeout.connect(self._tick_colors)

        self._apply_pill_style()

    @property
    def state(self) -> str:
        return self._state

    def set_state(self, state: str, text: str | None = None) -> None:
        """Update the pill state and optionally override the displayed status word."""
        self._state = normalize_state(state)
        self._custom_text = text
        vis = _state_visual(self._state)

        self.dot.set_state(self._state)
        self.label.setText(text if text is not None else vis.label)

        self._tgt_bg = QColor(vis.pill_bg)
        border_alpha = 90 if self._state == "offline" else 125
        self._tgt_border = _with_alpha(vis.accent, border_alpha)
        if not self._transition_timer.isActive():
            self._transition_timer.start()

    def _tick_colors(self) -> None:
        self._cur_bg = _lerp_color(self._cur_bg, self._tgt_bg, 0.16)
        self._cur_border = _lerp_color(self._cur_border, self._tgt_border, 0.16)
        self._apply_pill_style()
        if (
            abs(self._cur_bg.red() - self._tgt_bg.red()) <= 1
            and abs(self._cur_bg.green() - self._tgt_bg.green()) <= 1
            and abs(self._cur_bg.blue() - self._tgt_bg.blue()) <= 1
            and abs(self._cur_border.red() - self._tgt_border.red()) <= 1
            and abs(self._cur_border.green() - self._tgt_border.green()) <= 1
            and abs(self._cur_border.blue() - self._tgt_border.blue()) <= 1
        ):
            self._cur_bg = QColor(self._tgt_bg)
            self._cur_border = QColor(self._tgt_border)
            self._apply_pill_style()
            self._transition_timer.stop()

    def _apply_pill_style(self) -> None:
        text_color = QtPalette.TEXT_SECONDARY if self._state == "offline" else QtPalette.TEXT
        self.label.setStyleSheet(
            f"background: transparent; color: {text_color}; font-size: 12px; font-weight: 600;"
        )
        self.setStyleSheet(
            f"StatusPillWidget {{"
            f"  background-color: {self._cur_bg.name(QColor.NameFormat.HexArgb)};"
            f"  border: 1px solid {self._cur_border.name(QColor.NameFormat.HexArgb)};"
            f"  border-radius: 13px;"
            f"}}"
        )


def create_tray_icon(state: str = "ready") -> QIcon:
    """Render a crisp 64x64 SkyBlitz tray icon with a corner status badge."""
    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    vis = _state_visual(state)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    logo = _load_logo_pixmap()
    if logo is not None:
        badge_center = QPointF(31.0, 31.0)
        badge_r = 26.5

        bg_grad = QRadialGradient(badge_center, badge_r)
        bg_grad.setColorAt(0.0, QColor(QtPalette.ELEVATED))
        bg_grad.setColorAt(1.0, QColor(QtPalette.BG))
        p.setPen(QPen(QColor(vis.accent), 2.2))
        p.setBrush(bg_grad)
        p.drawEllipse(badge_center, badge_r, badge_r)

        scaled = logo.scaled(
            54,
            54,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        p.save()
        if vis.key == "offline":
            p.setOpacity(0.55)
        p.drawPixmap(
            QPointF(badge_center.x() - scaled.width() * 0.5, badge_center.y() - scaled.height() * 0.5),
            scaled,
        )
        p.restore()
    else:
        bg_rect = QRectF(3.0, 3.0, 58.0, 58.0)
        bg_grad = QLinearGradient(bg_rect.topLeft(), bg_rect.bottomRight())
        bg_grad.setColorAt(0.0, QColor(QtPalette.ELEVATED))
        bg_grad.setColorAt(1.0, QColor(QtPalette.BG))
        p.setPen(QPen(QColor(QtPalette.BORDER_STRONG), 2.0))
        p.setBrush(bg_grad)
        p.drawRoundedRect(bg_rect, 16.0, 16.0)

        cx, cy, r = 31.0, 32.0, 18.0
        drop_path = _build_teardrop_path(cx, cy, r)
        hi_color = QColor("#677084") if vis.key == "offline" else QColor(QtPalette.CANOPY_HOVER)
        lo_color = QColor("#3E4554") if vis.key == "offline" else QColor(QtPalette.CANOPY_DEEP)
        drop_grad = QRadialGradient(QPointF(cx - r * 0.28, cy - r * 0.28), r * 1.6)
        drop_grad.setColorAt(0.0, hi_color)
        drop_grad.setColorAt(0.68, QColor(QtPalette.CANOPY) if vis.key != "offline" else lo_color)
        drop_grad.setColorAt(1.0, lo_color)
        p.setPen(QPen(QColor(255, 255, 255, 130), 1.4))
        p.setBrush(drop_grad)
        p.drawPath(drop_path)

    # Corner status dot with solid dark cutout border
    badge_center = QPointF(50.0, 50.0)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(QtPalette.BG))
    p.drawEllipse(badge_center, 9.5, 9.5)

    p.setBrush(QColor(vis.accent))
    p.drawEllipse(badge_center, 6.8, 6.8)

    p.end()
    return QIcon(pixmap)


# ---------------------------------------------------------------------------
# Win32 visual & capture-exclusion helpers (safely guarded)
# ---------------------------------------------------------------------------

_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_USE_IMMERSIVE_DARK_MODE_LEGACY = 19
_WDA_NONE = 0x00000000
_WDA_EXCLUDEFROMCAPTURE = 0x00000011


def _resolve_win32_hwnd(widget: QWidget | None) -> int | None:
    """Safely obtain a real Win32 HWND for ``widget``, or ``None`` in headless/non-Win32 runs."""
    if sys.platform != "win32" or widget is None:
        return None
    try:
        app = QtWidgets.QApplication.instance()
        if app is not None and app.platformName().lower() in ("offscreen", "minimal", "minimalegl"):
            return None
        hwnd = int(widget.winId())
        if not hwnd:
            return None
        import ctypes

        user32 = ctypes.windll.user32
        user32.IsWindow.argtypes = [ctypes.c_void_p]
        user32.IsWindow.restype = ctypes.c_int
        if not user32.IsWindow(ctypes.c_void_p(hwnd)):
            return None
        return hwnd
    except Exception:
        return None


def apply_dark_titlebar(widget: QWidget | None) -> bool:
    """Request Windows DWM immersive dark title bar on ``widget`` via ``DwmSetWindowAttribute(20)``."""
    hwnd = _resolve_win32_hwnd(widget)
    if not hwnd:
        return False
    try:
        import ctypes

        val = ctypes.c_int(1)
        dwmapi = ctypes.windll.dwmapi
        dwmapi.DwmSetWindowAttribute.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_uint,
        ]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long

        for attr in (_DWMWA_USE_IMMERSIVE_DARK_MODE, _DWMWA_USE_IMMERSIVE_DARK_MODE_LEGACY):
            hr = dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(attr),
                ctypes.byref(val),
                ctypes.sizeof(val),
            )
            if hr == 0:
                return True
        return False
    except Exception:
        return False


def set_exclude_from_capture(widget: QWidget | None, excluded: bool) -> bool:
    """Toggle ``WDA_EXCLUDEFROMCAPTURE`` (``0x11``) on ``widget`` so screenshots omit it."""
    hwnd = _resolve_win32_hwnd(widget)
    if not hwnd:
        return False
    try:
        import ctypes

        affinity = _WDA_EXCLUDEFROMCAPTURE if excluded else _WDA_NONE
        user32 = ctypes.windll.user32
        user32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.SetWindowDisplayAffinity.restype = ctypes.c_int
        return bool(user32.SetWindowDisplayAffinity(ctypes.c_void_p(hwnd), ctypes.c_uint(affinity)))
    except Exception:
        return False


__all__ = [
    "QT_STYLESHEET",
    "QtPalette",
    "AnimatedDropWidget",
    "VoiceWaveformWidget",
    "PulsingDot",
    "StatusPillWidget",
    "create_app_icon",
    "create_tray_icon",
    "apply_dark_titlebar",
    "set_exclude_from_capture",
    "normalize_state",
]
