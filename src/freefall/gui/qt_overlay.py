"""60 FPS hardware-composited translucent Qt6 Windows overlay for SkyBlitz.

Provides a two-window HUD matching ``freefall.overlay.WindowsOverlay``:
  1. ``_InkCanvasWindow``: Click-through full-monitor-work-area translucent
     canvas rendering vector highlights, corner brackets, circles, curved/straight
     arrows, step badges, expanding click ripples, a flight-interpolated Drop
     cursor with an 8-dot glow trail, and a bottom-center dark-glass caption
     bubble.
  2. ``_FloatingPillWindow``: Interactive non-activating draggable frosted pill
     displaying status dot, ``"SkyBlitz · <State>"``, detail snippet, elapsed
     timer / mic indicator, ``Stop`` button, and an expandable confirmation card
     with a 1.0s settle-safety circular countdown arc.
"""

from __future__ import annotations

import math
import time
from collections import deque
from typing import Any, Callable

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from ..overlay import win32
from ..overlay.state import (
    BuddyState,
    COLOR_BG_SURFACE,
    COLOR_BUTTON_BG,
    COLOR_BUTTON_HOVER,
    COLOR_CANOPY,
    COLOR_CUTAWAY,
    COLOR_HOLD,
    COLOR_LANDED,
    COLOR_SKY,
    COLOR_TEXT,
    COLOR_TEXT_MUTED,
    ConfirmState,
    DrawItem,
    OverlaySnapshot,
    OverlayState,
    STATE_COLORS,
    STATE_LABELS,
)

# Visual design tokens
_PILL_BG = "#141821"
_PILL_BORDER = "#2B3347"
_PILL_RADIUS = 22.0
_CARD_RADIUS = 18.0
_PILL_HEIGHT = 44.0
_EDGE_MARGIN = 18
_FONT_FAMILY = "Segoe UI"

# Adaptive frame intervals
_ACTIVE_TICK_MS = 16   # ~60 FPS while animating
_IDLE_TICK_MS = 120    # ~8 Hz when static
_TOPMOST_REFRESH_S = 2.0

# Drop cursor flight & trail constants
_FLIGHT_SPEED = 16.0
_TRAIL_MAX_DOTS = 8
_TRAIL_TTL_S = 0.36
_TRAIL_MIN_STEP_PX = 3.0

_STATE_MAP: dict[str, str] = {
    "ready": "idle",
    "idle": "idle",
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

_CAPTION_TINTS: dict[str, tuple[str, str]] = {
    "hear": (COLOR_SKY, "Listening"),
    "say": (COLOR_CANOPY, "SkyBlitz"),
    "info": (COLOR_LANDED, "Notice"),
    "error": (COLOR_CUTAWAY, "Alert"),
}

_DRAW_FIELDS = frozenset(DrawItem.__dataclass_fields__.keys()) - {"kind", "created_at"}


def _qcolor(hex_color: str, alpha: float = 1.0) -> QColor:
    c = QColor(hex_color)
    if not c.isValid():
        c = QColor(COLOR_CANOPY)
    c.setAlpha(max(0, min(255, int(round(alpha * 255.0)))))
    return c


def _format_elapsed(seconds: float) -> str:
    total = max(0, int(seconds))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def _wrap_lines(text: str, metrics: QFontMetricsF, max_width: float, max_lines: int = 4) -> list[str]:
    """Word-wrap text to fit ``max_width`` in logical pixels, capped at ``max_lines``."""
    lines: list[str] = []
    for para in (text.splitlines() or [""]):
        words = para.split()
        if not words:
            lines.append("")
            continue
        cur = words[0]
        for word in words[1:]:
            candidate = f"{cur} {word}"
            if metrics.horizontalAdvance(candidate) <= max_width:
                cur = candidate
            else:
                lines.append(cur)
                cur = word
                if len(lines) >= max_lines:
                    break
        if len(lines) < max_lines:
            lines.append(cur)
        if len(lines) >= max_lines:
            break
    if not lines:
        return [""]
    if len(lines) == max_lines:
        lines[-1] = metrics.elidedText(lines[-1], Qt.TextElideMode.ElideRight, max_width)
    return lines


def _is_real_win32_gui() -> bool:
    return win32.IS_WINDOWS and QGuiApplication.platformName() != "offscreen"


class _StateWakeBridge(QObject):
    """Thread-safe signal bridge to wake the Qt overlay loop from worker threads."""

    wake = Signal()


class _InkCanvasWindow(QWidget):
    """Click-through translucent HUD canvas spanning the active monitor work area."""

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

        self._snap: OverlaySnapshot | None = None
        self._work_area: tuple[int, int, int, int] = (0, 0, 1920, 1080)
        self._dpr: float = 1.0
        self._excluded: bool = True

        # Flight-interpolated Drop cursor & 8-dot glow trail (physical screen coords)
        self._dot_x: float | None = None
        self._dot_y: float | None = None
        self._trail: deque[tuple[float, float, float]] = deque(maxlen=_TRAIL_MAX_DOTS)
        self._cursor_mode: bool = False

        self._font_label = QFont(_FONT_FAMILY, 9, QFont.Weight.DemiBold)
        self._font_step = QFont(_FONT_FAMILY, 9, QFont.Weight.Bold)
        self._font_caption = QFont(_FONT_FAMILY, 10, QFont.Weight.Normal)
        self._font_caption_tag = QFont(_FONT_FAMILY, 8, QFont.Weight.Bold)

    def sync_win32(self, *, excluded: bool | None = None) -> None:
        if excluded is not None:
            self._excluded = bool(excluded)
        if not _is_real_win32_gui():
            return
        hwnd = int(self.winId())
        if hwnd:
            win32.make_click_through(hwnd)
            win32.set_exclude_from_capture(hwnd, self._excluded)

    def keep_topmost(self) -> None:
        if not _is_real_win32_gui():
            return
        hwnd = int(self.winId())
        if hwnd:
            win32.keep_topmost(hwnd)

    def showEvent(self, event: Any) -> None:  # noqa: N802
        super().showEvent(event)
        self.sync_win32()

    def set_work_area(self, area: tuple[int, int, int, int]) -> None:
        if area == self._work_area and self.width() > 0:
            return
        self._work_area = area
        left, top, right, bottom = area
        cx = (left + right) * 0.5
        cy = (top + bottom) * 0.5
        matched_screen = None
        for scr in QGuiApplication.screens():
            sr = scr.geometry()
            sdpr = max(1.0, float(scr.devicePixelRatio()))
            px1 = sr.x() * sdpr
            py1 = sr.y() * sdpr
            px2 = (sr.x() + sr.width()) * sdpr
            py2 = (sr.y() + sr.height()) * sdpr
            if px1 <= cx <= px2 and py1 <= cy <= py2:
                matched_screen = scr
                break
        if matched_screen is not None and abs(matched_screen.devicePixelRatio() - 1.0) > 1e-3:
            self._dpr = float(matched_screen.devicePixelRatio())
            avail = matched_screen.availableGeometry()
            self.setGeometry(avail)
        else:
            self._dpr = 1.0
            self.setGeometry(left, top, max(1, right - left), max(1, bottom - top))

    def step_flight(self, snap: OverlaySnapshot, now: float, dt: float) -> bool:
        """Advance Drop cursor flight easing and prune faded trail dots."""
        animating = False
        while self._trail and (now - self._trail[0][2]) >= _TRAIL_TTL_S:
            self._trail.popleft()

        target = snap.target
        if target is None:
            self._dot_x = None
            self._dot_y = None
            return bool(self._trail)

        tx, ty = target.x, target.y
        if self._dot_x is None or self._dot_y is None:
            self._dot_x, self._dot_y = tx, ty
            self._trail.clear()
            return False

        dx = tx - self._dot_x
        dy = ty - self._dot_y
        dist = math.hypot(dx, dy)
        if dist >= 0.6:
            # Smooth critically-damped exponential flight easing
            t = 1.0 - math.exp(-_FLIGHT_SPEED * max(0.001, min(0.05, dt)))
            self._dot_x += dx * t
            self._dot_y += dy * t
            if (
                not self._trail
                or math.hypot(self._dot_x - self._trail[-1][0], self._dot_y - self._trail[-1][1]) >= _TRAIL_MIN_STEP_PX
            ):
                self._trail.append((self._dot_x, self._dot_y, now))
            animating = True
        else:
            self._dot_x, self._dot_y = tx, ty

        if self._trail:
            animating = True
        return animating

    def set_snapshot(self, snap: OverlaySnapshot) -> None:
        self._snap = snap

    def _to_local(self, px: float, py: float) -> tuple[float, float]:
        ox, oy = self._work_area[0], self._work_area[1]
        inv = 1.0 / self._dpr
        return ((px - ox) * inv, (py - oy) * inv)

    def _scale(self, val: float) -> float:
        return val / self._dpr

    def paintEvent(self, _event: Any) -> None:  # noqa: N802
        snap = self._snap
        if snap is None or not snap.visible:
            return
        now = time.monotonic()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        # 1. Draw items (boxes, highlights, circles, arrows, lines, steps, labels)
        for item in snap.draws:
            self._paint_draw_item(painter, item, now)

        # 2. Expanding click ripples
        for ripple in snap.ripples:
            p = ripple.progress(now)
            if p >= 1.0:
                continue
            cx, cy = self._to_local(ripple.x, ripple.y)
            ease = 1.0 - (1.0 - p) ** 3
            alpha = (1.0 - p) ** 1.35
            rad = self._scale(6.0 + (ripple.max_radius - 6.0) * ease)

            # Soft outer glow ring
            glow_pen = QPen(_qcolor(ripple.color, alpha * 0.28), max(1.0, 6.0 * (1.0 - p)))
            painter.setPen(glow_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), rad, rad)

            # Crisp primary ring
            ring_pen = QPen(_qcolor(ripple.color, alpha * 0.92), max(1.2, 3.0 * (1.0 - p)))
            painter.setPen(ring_pen)
            painter.drawEllipse(QPointF(cx, cy), rad, rad)

            # Secondary inner echo ring
            if p < 0.72:
                inner_r = rad * 0.56
                inner_alpha = alpha * (1.0 - p / 0.72) * 0.75
                painter.setPen(QPen(_qcolor(ripple.color, inner_alpha), 1.6))
                painter.drawEllipse(QPointF(cx, cy), inner_r, inner_r)

        # 3. Drop cursor + 8-dot glow trail
        if snap.target is not None and self._dot_x is not None and self._dot_y is not None:
            self._paint_cursor_and_trail(painter, snap, now)

        # 4. Bottom-center floating dark-glass caption bubble
        if snap.caption is not None:
            self._paint_caption_bubble(painter, snap, now)

        painter.end()

    def _paint_draw_item(self, p: QPainter, item: DrawItem, now: float) -> None:
        ratio = item.remaining_ratio(now)
        if ratio <= 0.0:
            return
        kind = item.kind
        color = item.color
        stroke_w = max(1.2, item.width)

        if kind in ("box", "highlight"):
            x1, y1 = self._to_local(item.x, item.y)
            w, h = self._scale(item.w), self._scale(item.h)
            if w <= 1.0 or h <= 1.0:
                return
            rect = QRectF(x1, y1, w, h)
            rad = min(12.0, w * 0.16, h * 0.16)

            # Outer glow layers
            for gw, ga in ((8.0, 0.12), (4.5, 0.24)):
                p.setPen(QPen(_qcolor(color, ga * ratio), stroke_w + gw))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(rect, rad, rad)

            # Translucent tinted fill + crisp border
            p.setPen(QPen(_qcolor(color, 0.92 * ratio), stroke_w))
            p.setBrush(_qcolor(color, 0.12 * ratio))
            p.drawRoundedRect(rect, rad, rad)

            # Crisp corner brackets
            bracket = min(14.0, w * 0.24, h * 0.24)
            b_pen = QPen(_qcolor(color, 1.0 * ratio), stroke_w + 1.0)
            b_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(b_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            x2, y2 = x1 + w, y1 + h
            for cx, cy, sx, sy in (
                (x1, y1, 1, 1),
                (x2, y1, -1, 1),
                (x1, y2, 1, -1),
                (x2, y2, -1, -1),
            ):
                p.drawLine(QPointF(cx, cy), QPointF(cx + sx * bracket, cy))
                p.drawLine(QPointF(cx, cy), QPointF(cx, cy + sy * bracket))

            if item.label:
                tag_y = y1 - 28.0 if y1 > 32.0 else y2 + 6.0
                self._paint_tag_pill(p, x1, tag_y, item.label, color, ratio)

        elif kind == "circle":
            cx, cy = self._to_local(item.x, item.y)
            r = max(4.0, self._scale(item.r))
            for gw, ga in ((8.0, 0.12), (4.0, 0.24)):
                p.setPen(QPen(_qcolor(color, ga * ratio), stroke_w + gw))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(cx, cy), r, r)
            p.setPen(QPen(_qcolor(color, 0.94 * ratio), stroke_w))
            p.setBrush(_qcolor(color, 0.10 * ratio))
            p.drawEllipse(QPointF(cx, cy), r, r)
            if item.label:
                self._paint_tag_pill(p, cx + r + 8.0, cy - 12.0, item.label, color, ratio)

        elif kind == "line":
            x1, y1 = self._to_local(item.x1, item.y1)
            x2, y2 = self._to_local(item.x2, item.y2)
            for col, width in (
                (_qcolor(color, 0.20 * ratio), stroke_w + 5.0),
                (_qcolor(_PILL_BG, 0.85 * ratio), stroke_w + 2.2),
                (_qcolor(color, 0.95 * ratio), stroke_w),
            ):
                pen = QPen(col, width)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        elif kind == "arrow":
            self._paint_arrow(p, item, ratio, stroke_w)

        elif kind == "step":
            cx, cy = self._to_local(item.x, item.y)
            r = 13.5
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_qcolor(color, 0.26 * ratio))
            p.drawEllipse(QPointF(cx, cy), r + 4.0, r + 4.0)

            p.setPen(QPen(_qcolor(COLOR_TEXT, 0.95 * ratio), 1.5))
            p.setBrush(_qcolor(color, 0.96 * ratio))
            p.drawEllipse(QPointF(cx, cy), r, r)

            p.setFont(self._font_step)
            p.setPen(_qcolor(_PILL_BG, ratio))
            p.drawText(QRectF(cx - r, cy - r, r * 2, r * 2), Qt.AlignmentFlag.AlignCenter, str(item.step))
            if item.label:
                self._paint_tag_pill(p, cx + r + 8.0, cy - 12.0, item.label, color, ratio)

        elif kind in ("label", "text"):
            text = item.text or item.label
            if text:
                lx, ly = self._to_local(item.x, item.y)
                self._paint_tag_pill(p, lx, ly, text, color, ratio)

    def _paint_arrow(self, p: QPainter, item: DrawItem, ratio: float, stroke_w: float) -> None:
        x1, y1 = self._to_local(item.x1, item.y1)
        x2, y2 = self._to_local(item.x2, item.y2)
        dx, dy = x2 - x1, y2 - y1
        dist = math.hypot(dx, dy)
        if dist < 2.0:
            return

        path = QPainterPath(QPointF(x1, y1))
        if dist >= 44.0:
            # Subtle organic curve perpendicular to arrow vector
            curve_off = min(28.0, dist * 0.12)
            nx, ny = -dy / dist, dx / dist
            ctrl = QPointF((x1 + x2) * 0.5 + nx * curve_off, (y1 + y2) * 0.5 + ny * curve_off)
            path.quadTo(ctrl, QPointF(x2, y2))
            tx, ty = x2 - ctrl.x(), y2 - ctrl.y()
            mid_pt = path.pointAtPercent(0.5)
        else:
            path.lineTo(QPointF(x2, y2))
            tx, ty = dx, dy
            mid_pt = QPointF((x1 + x2) * 0.5, (y1 + y2) * 0.5)

        t_len = math.hypot(tx, ty) or 1.0
        ux, uy = tx / t_len, ty / t_len
        head_len = min(14.0, max(9.0, dist * 0.25))
        head_w = head_len * 0.48
        base_x, base_y = x2 - ux * head_len, y2 - uy * head_len
        px, py = -uy, ux

        p.setBrush(Qt.BrushStyle.NoBrush)
        for col, width in (
            (_qcolor(color := item.color, 0.22 * ratio), stroke_w + 5.5),
            (_qcolor(_PILL_BG, 0.85 * ratio), stroke_w + 2.2),
            (_qcolor(color, 0.96 * ratio), stroke_w),
        ):
            pen = QPen(col, width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawPath(path)

        # Crisp filled triangular arrowhead
        head = QPolygonF([
            QPointF(x2, y2),
            QPointF(base_x + px * head_w, base_y + py * head_w),
            QPointF(base_x - px * head_w, base_y - py * head_w),
        ])
        p.setPen(QPen(_qcolor(_PILL_BG, 0.85 * ratio), 1.4))
        p.setBrush(_qcolor(color, 0.98 * ratio))
        p.drawPolygon(head)

        if item.label:
            self._paint_tag_pill(p, mid_pt.x() + 8.0, mid_pt.y() - 14.0, item.label, color, ratio)

    def _paint_tag_pill(
        self,
        p: QPainter,
        x: float,
        y: float,
        text: str,
        accent: str,
        alpha: float = 1.0,
    ) -> None:
        p.setFont(self._font_label)
        fm = QFontMetricsF(self._font_label)
        tw = fm.horizontalAdvance(text)
        h = 24.0
        w = max(32.0, tw + 28.0)
        rect = QRectF(x, y, w, h)

        p.setPen(QPen(_qcolor(accent, 0.88 * alpha), 1.3))
        p.setBrush(_qcolor(_PILL_BG, 0.90 * alpha))
        p.drawRoundedRect(rect, 8.0, 8.0)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_qcolor(accent, alpha))
        p.drawEllipse(QPointF(x + 11.0, y + h * 0.5), 3.0, 3.0)

        p.setPen(_qcolor(COLOR_TEXT, alpha))
        p.drawText(QRectF(x + 19.0, y, w - 24.0, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)

    def _paint_cursor_and_trail(self, p: QPainter, snap: OverlaySnapshot, now: float) -> None:
        accent = STATE_COLORS.get(snap.status, COLOR_CANOPY)
        trail_len = len(self._trail)

        # 8-dot glow trail along flight path
        for idx, (tx, ty, ts) in enumerate(self._trail):
            age = max(0.0, min(1.0, 1.0 - (now - ts) / _TRAIL_TTL_S))
            rank = (idx + 1) / max(1, trail_len)
            alpha = age * rank * 0.68
            if alpha <= 0.02:
                continue
            lx, ly = self._to_local(tx, ty)
            dot_r = 1.6 + 3.2 * rank * age
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_qcolor(accent, alpha * 0.28))
            p.drawEllipse(QPointF(lx, ly), dot_r * 2.1, dot_r * 2.1)
            p.setBrush(_qcolor(accent, alpha))
            p.drawEllipse(QPointF(lx, ly), dot_r, dot_r)

        # Active Drop cursor indicator
        dx, dy = self._to_local(self._dot_x or 0.0, self._dot_y or 0.0)
        pulse = 0.5 + 0.5 * math.sin(now * 6.0)
        ring_r = 12.5 + 3.2 * pulse if snap.status != BuddyState.IDLE else 11.0

        # Ambient glow aura
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_qcolor(accent, 0.16 + 0.08 * pulse))
        p.drawEllipse(QPointF(dx, dy), ring_r + 6.0, ring_r + 6.0)

        # Contrast halo + crisp accent ring
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_qcolor(_PILL_BG, 0.88), 4.0))
        p.drawEllipse(QPointF(dx, dy), ring_r, ring_r)
        p.setPen(QPen(_qcolor(accent, 0.96), 2.2))
        p.drawEllipse(QPointF(dx, dy), ring_r, ring_r)

        if self._cursor_mode:
            # Independent SkyBlitz Cursor precision crosshairs
            inner_tick = ring_r + 3.0
            outer_tick = ring_r + 9.5
            p.setPen(QPen(_qcolor(_PILL_BG, 0.85), 3.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for ax, ay in ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)):
                p.drawLine(QPointF(dx + ax * inner_tick, dy + ay * inner_tick), QPointF(dx + ax * outer_tick, dy + ay * outer_tick))
            p.setPen(QPen(_qcolor(COLOR_LANDED, 0.95), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for ax, ay in ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)):
                p.drawLine(QPointF(dx + ax * inner_tick, dy + ay * inner_tick), QPointF(dx + ax * outer_tick, dy + ay * outer_tick))

        # Center cursor jewel
        p.setPen(QPen(_qcolor(_PILL_BG, 0.95), 1.5))
        p.setBrush(_qcolor(COLOR_LANDED if self._cursor_mode else accent, 1.0))
        p.drawEllipse(QPointF(dx, dy), 5.0, 5.0)

        if snap.target and snap.target.label:
            self._paint_tag_pill(p, dx + 19.0, dy - 12.0, snap.target.label, COLOR_LANDED if self._cursor_mode else accent)

    def _paint_caption_bubble(self, p: QPainter, snap: OverlaySnapshot, now: float) -> None:
        cap = snap.caption
        if cap is None:
            return
        alpha = 1.0
        if cap.ttl > 0 and not math.isinf(cap.ttl):
            rem = cap.ttl - (now - cap.created_at)
            if rem <= 0.0:
                return
            if rem < 0.5:
                alpha = max(0.0, rem / 0.5)

        accent, role_title = _CAPTION_TINTS.get(cap.kind, (COLOR_CANOPY, "SkyBlitz"))
        fm_body = QFontMetricsF(self._font_caption)
        fm_tag = QFontMetricsF(self._font_caption_tag)

        max_bubble_w = min(560.0, max(240.0, self.width() * 0.52))
        pad_x = 16.0
        pad_y = 11.0
        tag_w = fm_tag.horizontalAdvance(role_title) + 18.0
        text_max_w = max(140.0, max_bubble_w - pad_x * 2 - 14.0)
        lines = _wrap_lines(cap.text, fm_body, text_max_w, max_lines=3)
        line_h = max(19.0, fm_body.height() + 2.0)
        content_w = max([tag_w] + [fm_body.horizontalAdvance(ln) for ln in lines])

        bw = min(max_bubble_w, max(180.0, content_w + pad_x * 2 + 12.0))
        bh = pad_y * 2 + 18.0 + len(lines) * line_h
        bx = (self.width() - bw) * 0.5
        by = self.height() - bh - 26.0

        rect = QRectF(bx, by, bw, bh)
        # Soft drop shadow
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_qcolor("#05070B", 0.36 * alpha))
        p.drawRoundedRect(rect.adjusted(-2.0, 2.0, 2.0, 5.0), 16.0, 16.0)

        # Dark-glass card fill + semantic tint wash
        p.setPen(QPen(_qcolor(accent, 0.55 * alpha), 1.3))
        p.setBrush(_qcolor(_PILL_BG, 0.90 * alpha))
        p.drawRoundedRect(rect, 15.0, 15.0)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_qcolor(accent, 0.08 * alpha))
        p.drawRoundedRect(rect.adjusted(1.0, 1.0, -1.0, -1.0), 14.0, 14.0)

        # Left glowing accent stripe
        stripe_pen = QPen(_qcolor(accent, 0.95 * alpha), 3.0)
        stripe_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(stripe_pen)
        p.drawLine(QPointF(bx + 10.0, by + 11.0), QPointF(bx + 10.0, by + bh - 11.0))

        # Role tag header
        p.setFont(self._font_caption_tag)
        p.setPen(_qcolor(accent, 0.95 * alpha))
        p.drawText(QRectF(bx + pad_x + 4.0, by + pad_y - 1.0, bw - pad_x * 2, 16.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, role_title.upper())

        # Caption text lines
        p.setFont(self._font_caption)
        p.setPen(_qcolor(COLOR_TEXT, 0.98 * alpha))
        ty = by + pad_y + 18.0
        for ln in lines:
            p.drawText(QRectF(bx + pad_x + 4.0, ty, bw - pad_x * 2 - 4.0, line_h),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, ln)
            ty += line_h


class _FloatingPillWindow(QWidget):
    """Interactive non-activating floating pill + expandable confirm card."""

    def __init__(self, state: OverlayState) -> None:
        super().__init__(None)
        self._state = state
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setMouseTracking(True)

        self._snap: OverlaySnapshot | None = None
        self._detail: str = ""
        self._state_word: str = "Ready"
        self._excluded: bool = True

        self._work_area: tuple[int, int, int, int] = (0, 0, 1920, 1080)
        self._logical_area: QRectF = QRectF(0.0, 0.0, 1920.0, 1080.0)
        self._dpr: float = 1.0

        # Smooth geometry animation (bottom-right anchored unless user dragged)
        self._cur_w: float = 240.0
        self._cur_h: float = _PILL_HEIGHT
        self._target_w: float = 240.0
        self._target_h: float = _PILL_HEIGHT
        self._custom_br: tuple[float, float] | None = None  # custom bottom-right logical anchor
        self._drag_origin: tuple[float, float, float, float] | None = None

        self._hover_btn: str | None = None
        self._btn_boxes: dict[str, QRectF] = {}
        self._on_start: Callable[[], None] | None = None
        self._on_end_app: Callable[[], None] | None = None
        self._on_hide_overlay: Callable[[], None] | None = None
        self._allow_close_app: bool = True

        self._font_title = QFont(_FONT_FAMILY, 9, QFont.Weight.Bold)
        self._font_detail = QFont(_FONT_FAMILY, 9, QFont.Weight.Normal)
        self._font_small = QFont(_FONT_FAMILY, 8, QFont.Weight.Medium)
        self._font_btn = QFont(_FONT_FAMILY, 9, QFont.Weight.DemiBold)

        self.resize(int(self._cur_w), int(self._cur_h))

    def sync_win32(self, *, excluded: bool | None = None) -> None:
        if excluded is not None:
            self._excluded = bool(excluded)
        if not _is_real_win32_gui():
            return
        hwnd = int(self.winId())
        if hwnd:
            win32.make_interactive_overlay(hwnd)
            win32.set_exclude_from_capture(hwnd, self._excluded)

    def keep_topmost(self) -> None:
        if not _is_real_win32_gui():
            return
        hwnd = int(self.winId())
        if hwnd:
            win32.keep_topmost(hwnd)

    def showEvent(self, event: Any) -> None:  # noqa: N802
        super().showEvent(event)
        self.sync_win32()

    def set_work_area(self, area: tuple[int, int, int, int]) -> None:
        self._work_area = area
        left, top, right, bottom = area
        cx = (left + right) * 0.5
        cy = (top + bottom) * 0.5
        matched_screen = None
        for scr in QGuiApplication.screens():
            sr = scr.geometry()
            sdpr = max(1.0, float(scr.devicePixelRatio()))
            if sr.x() * sdpr <= cx <= (sr.x() + sr.width()) * sdpr and sr.y() * sdpr <= cy <= (sr.y() + sr.height()) * sdpr:
                matched_screen = scr
                break
        if matched_screen is not None and abs(matched_screen.devicePixelRatio() - 1.0) > 1e-3:
            self._dpr = float(matched_screen.devicePixelRatio())
            avail = matched_screen.availableGeometry()
            self._logical_area = QRectF(avail)
        else:
            self._dpr = 1.0
            self._logical_area = QRectF(left, top, max(1.0, float(right - left)), max(1.0, float(bottom - top)))
        self._apply_geometry()

    def set_status_info(self, state_word: str, detail: str) -> None:
        self._state_word = state_word
        self._detail = detail

    def _compute_target_size(self, snap: OverlaySnapshot) -> tuple[float, float]:
        if snap.confirm is not None:
            cw = 352.0
            fm = QFontMetricsF(self._font_detail)
            lines = _wrap_lines(snap.confirm.summary or "Confirm this action?", fm, cw - 32.0, max_lines=4)
            body_h = max(24.0, len(lines) * max(18.0, fm.height() + 2.0))
            ch = 44.0 + body_h + 54.0
            return (cw, ch)

        fm_title = QFontMetricsF(self._font_title)
        fm_detail = QFontMetricsF(self._font_detail)
        fm_small = QFontMetricsF(self._font_small)

        title_text = f"SkyBlitz · {self._state_word}"
        title_w = fm_title.horizontalAdvance(title_text)

        detail_w = 0.0
        if self._detail:
            detail_w = min(160.0, fm_detail.horizontalAdvance(self._detail) + 12.0)

        show_elapsed = snap.status in (
            BuddyState.LISTENING,
            BuddyState.THINKING,
            BuddyState.WORKING,
            BuddyState.WAITING,
            BuddyState.PAUSED,
        )
        elapsed_w = (fm_small.horizontalAdvance("00:00") + 10.0) if show_elapsed else 0.0
        mic_w = 20.0 if (snap.mic_active or snap.status == BuddyState.LISTENING) else 0.0
        stop_w = 56.0
        end_w = 34.0
        pw = max(254.0, min(500.0, 38.0 + title_w + detail_w + elapsed_w + mic_w + stop_w + end_w + 26.0))
        return (pw, _PILL_HEIGHT)

    def step_layout(self, snap: OverlaySnapshot, dt: float) -> bool:
        """Smoothly interpolate pill/confirm card dimensions; return True while animating."""
        self._snap = snap
        tw, th = self._compute_target_size(snap)
        self._target_w, self._target_h = tw, th

        dw = tw - self._cur_w
        dh = th - self._cur_h
        animating = abs(dw) > 0.6 or abs(dh) > 0.6
        if animating:
            t = 1.0 - math.exp(-18.0 * max(0.001, min(0.05, dt)))
            self._cur_w += dw * t
            self._cur_h += dh * t
        else:
            self._cur_w, self._cur_h = tw, th

        self._apply_geometry()
        return animating

    def _apply_geometry(self) -> None:
        w = max(120, int(round(self._cur_w)))
        h = max(40, int(round(self._cur_h)))
        la = self._logical_area
        if self._custom_br is None:
            br_x = la.right() - _EDGE_MARGIN
            br_y = la.bottom() - _EDGE_MARGIN
        else:
            br_x, br_y = self._custom_br
        x = max(la.left() + 4.0, min(la.right() - w - 4.0, br_x - w))
        y = max(la.top() + 4.0, min(la.bottom() - h - 4.0, br_y - h))
        self.setGeometry(int(round(x)), int(round(y)), w, h)

    def _hit_button(self, pos: QPointF) -> str | None:
        for name, rect in self._btn_boxes.items():
            if rect.contains(pos):
                return name
        return None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        if self._drag_origin is not None:
            ox, oy, bx, by = self._drag_origin
            gp = event.globalPosition()
            new_br_x = bx + (gp.x() - ox)
            new_br_y = by + (gp.y() - oy)
            la = self._logical_area
            w, h = float(self.width()), float(self.height())
            new_br_x = max(la.left() + w + 4.0, min(la.right() - 4.0, new_br_x))
            new_br_y = max(la.top() + h + 4.0, min(la.bottom() - 4.0, new_br_y))
            self._custom_br = (new_br_x, new_br_y)
            self._apply_geometry()
            return

        hit = self._hit_button(pos)
        if hit != self._hover_btn:
            self._hover_btn = hit
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit else Qt.CursorShape.SizeAllCursor)
            self.update()

    def leaveEvent(self, _event: Any) -> None:  # noqa: N802
        if self._hover_btn is not None:
            self._hover_btn = None
            self.unsetCursor()
            self.update()

    def _show_context_menu(self, global_pos: Any) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background-color: #141821; color: #F4F6FA; border: 1px solid #364056; border-radius: 8px; padding: 4px; }"
            "QMenu::item { padding: 6px 14px; border-radius: 5px; }"
            "QMenu::item:selected { background-color: #FF6233; color: #FFFFFF; }"
        )
        stop_act = QAction("⏹ Stop Current Task", menu)
        stop_act.triggered.connect(self._state.trigger_stop)
        menu.addAction(stop_act)

        if self._on_hide_overlay is not None:
            hide_act = QAction("🫥 Hide Overlay", menu)
            hide_act.triggered.connect(self._on_hide_overlay)
            menu.addAction(hide_act)

        menu.addSeparator()
        end_act = QAction("✖ End (Exit SkyBlitz)", menu)
        end_act.triggered.connect(self._trigger_end_app)
        menu.addAction(end_act)
        menu.exec(global_pos)

    def _trigger_end_app(self) -> None:
        if self._on_end_app is not None:
            self._on_end_app()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            self._show_context_menu(event.globalPosition().toPoint())
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        hit = self._hit_button(event.position())
        if hit == "end":
            self._trigger_end_app()
            return
        if hit == "start":
            if self._on_start is not None:
                self._on_start()
            return
        if hit == "stop":
            self._state.trigger_stop()
            return
        if hit == "cancel":
            self._state.cancel_confirm()
            return
        if hit == "approve":
            self._state.approve_confirm()
            return

        gp = event.globalPosition()
        cur_br_x = float(self.x() + self.width())
        cur_br_y = float(self.y() + self.height())
        self._drag_origin = (gp.x(), gp.y(), cur_br_x, cur_br_y)

    def contextMenuEvent(self, event: Any) -> None:  # noqa: N802
        self._show_context_menu(event.globalPos())

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        if self._allow_close_app and self._on_end_app is not None:
            self._allow_close_app = False
            self._on_end_app()
        event.accept()

    def mouseReleaseEvent(self, _event: QMouseEvent) -> None:  # noqa: N802
        self._drag_origin = None

    def paintEvent(self, _event: Any) -> None:  # noqa: N802
        snap = self._snap
        if snap is None or not snap.visible:
            return
        now = time.monotonic()

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        self._btn_boxes.clear()
        if snap.confirm is not None:
            self._paint_confirm_card(p, snap.confirm, now)
        else:
            self._paint_status_pill(p, snap, now)
        p.end()

    def _paint_status_pill(self, p: QPainter, snap: OverlaySnapshot, now: float) -> None:
        w = float(self.width())
        h = float(self.height())
        rect = QRectF(1.0, 1.0, max(10.0, w - 2.0), max(10.0, h - 2.0))
        radius = min(_PILL_RADIUS, rect.height() * 0.5)

        # Frosted dark card surface + crisp slate border
        p.setPen(QPen(_qcolor(_PILL_BORDER, 0.95), 1.3))
        p.setBrush(_qcolor(_PILL_BG, 0.93))
        p.drawRoundedRect(rect, radius, radius)

        accent = STATE_COLORS.get(snap.status, COLOR_CANOPY)
        cy = h * 0.5
        dot_x = 20.0

        # Mini glowing animated state dot
        active_pulse = snap.status in (BuddyState.LISTENING, BuddyState.THINKING, BuddyState.WORKING)
        pulse = (0.5 + 0.5 * math.sin(now * 6.5)) if active_pulse else 0.25
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_qcolor(accent, 0.20 + 0.16 * pulse))
        p.drawEllipse(QPointF(dot_x, cy), 9.0 + (2.0 * pulse if active_pulse else 0.0), 9.0 + (2.0 * pulse if active_pulse else 0.0))
        if active_pulse:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(_qcolor(accent, 0.65), 1.2))
            halo_r = 7.2 + 2.2 * pulse
            p.drawEllipse(QPointF(dot_x, cy), halo_r, halo_r)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_qcolor(accent, 1.0))
        p.drawEllipse(QPointF(dot_x, cy), 4.6, 4.6)

        # Right-side controls first so we know remaining space for title + detail
        cursor_x = w - 8.0

        # Compact End (✕) button to terminate SkyBlitz completely from the overlay
        end_d = h - 14.0
        end_rect = QRectF(cursor_x - end_d, 7.0, end_d, end_d)
        end_hover = self._hover_btn == "end"
        p.setPen(QPen(_qcolor(COLOR_CUTAWAY if end_hover else _PILL_BORDER, 0.95), 1.1))
        p.setBrush(_qcolor(COLOR_CUTAWAY if end_hover else COLOR_BUTTON_BG, 0.96))
        p.drawEllipse(end_rect)
        p.setFont(self._font_btn)
        p.setPen(_qcolor(COLOR_TEXT, 1.0))
        p.drawText(end_rect, Qt.AlignmentFlag.AlignCenter, "✕")
        self._btn_boxes["end"] = end_rect
        cursor_x = end_rect.left() - 6.0

        # Dynamic Start / Stop pill button (Start voice when idle, Stop when active)
        is_busy = snap.mic_active or snap.status in (
            BuddyState.LISTENING,
            BuddyState.THINKING,
            BuddyState.WORKING,
        )
        btn_key = "stop" if is_busy else "start"
        btn_label = "Stop" if is_busy else "Start"
        btn_w = 56.0
        btn_rect = QRectF(cursor_x - btn_w, 7.0, btn_w, h - 14.0)
        btn_hover = self._hover_btn == btn_key
        btn_accent = COLOR_CUTAWAY if is_busy else COLOR_LANDED
        p.setPen(QPen(_qcolor(btn_accent if (btn_hover or not is_busy) else _PILL_BORDER, 0.95), 1.1))
        p.setBrush(_qcolor(btn_accent if btn_hover else (COLOR_BUTTON_BG if is_busy else "#133126"), 0.96))
        p.drawRoundedRect(btn_rect, (h - 14.0) * 0.5, (h - 14.0) * 0.5)
        p.setFont(self._font_btn)
        p.setPen(_qcolor(COLOR_TEXT, 1.0))
        p.drawText(btn_rect, Qt.AlignmentFlag.AlignCenter, btn_label)
        self._btn_boxes[btn_key] = btn_rect
        cursor_x = btn_rect.left() - 8.0

        # Live elapsed timer badge
        show_elapsed = snap.status in (
            BuddyState.LISTENING,
            BuddyState.THINKING,
            BuddyState.WORKING,
            BuddyState.WAITING,
            BuddyState.PAUSED,
        )
        if show_elapsed:
            elapsed_str = _format_elapsed(now - snap.status_since)
            fm_small = QFontMetricsF(self._font_small)
            ew = fm_small.horizontalAdvance(elapsed_str) + 4.0
            p.setFont(self._font_small)
            p.setPen(_qcolor(COLOR_TEXT_MUTED, 0.95))
            p.drawText(
                QRectF(cursor_x - ew, 0.0, ew, h),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                elapsed_str,
            )
            cursor_x -= ew + 6.0

        # Animated live mic badge
        if snap.mic_active or snap.status == BuddyState.LISTENING:
            bar_base_x = cursor_x - 14.0
            bar_pen = QPen(_qcolor(COLOR_SKY, 0.96), 2.1)
            bar_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(bar_pen)
            for idx in range(3):
                phase = 0.5 + 0.5 * math.sin(now * 9.5 + idx * 1.15)
                bh = 5.0 + 7.0 * phase
                bx = bar_base_x + idx * 4.5
                p.drawLine(QPointF(bx, cy - bh * 0.5), QPointF(bx, cy + bh * 0.5))
            cursor_x = bar_base_x - 8.0

        # Primary title: "SkyBlitz · <State>" + detail snippet
        text_left = 34.0
        avail_w = max(40.0, cursor_x - text_left)
        title_str = f"SkyBlitz · {self._state_word}"
        fm_title = QFontMetricsF(self._font_title)
        title_w = fm_title.horizontalAdvance(title_str)

        p.setFont(self._font_title)
        p.setPen(_qcolor(COLOR_TEXT, 1.0))
        drawn_title = fm_title.elidedText(title_str, Qt.TextElideMode.ElideRight, avail_w)
        p.drawText(
            QRectF(text_left, 0.0, avail_w, h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            drawn_title,
        )

        if self._detail and avail_w > title_w + 18.0:
            detail_left = text_left + title_w + 6.0
            detail_w = avail_w - title_w - 6.0
            fm_detail = QFontMetricsF(self._font_detail)
            detail_str = fm_detail.elidedText(f"· {self._detail}", Qt.TextElideMode.ElideRight, detail_w)
            p.setFont(self._font_detail)
            p.setPen(_qcolor(COLOR_TEXT_MUTED, 0.92))
            p.drawText(
                QRectF(detail_left, 0.0, detail_w, h),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                detail_str,
            )

    def _paint_confirm_card(self, p: QPainter, confirm: ConfirmState, now: float) -> None:
        w = float(self.width())
        h = float(self.height())
        rect = QRectF(1.0, 1.0, max(20.0, w - 2.0), max(20.0, h - 2.0))
        pad = 15.0

        # Card surface with warm Hold border
        p.setPen(QPen(_qcolor(COLOR_HOLD, 0.88), 1.5))
        p.setBrush(_qcolor(_PILL_BG, 0.95))
        p.drawRoundedRect(rect, _CARD_RADIUS, _CARD_RADIUS)

        # Header row: warning dot + "Confirm action" + circular countdown arc
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_qcolor(COLOR_HOLD, 1.0))
        p.drawEllipse(QPointF(pad + 5.0, 22.0), 4.8, 4.8)

        p.setFont(self._font_title)
        p.setPen(_qcolor(COLOR_TEXT, 1.0))
        p.drawText(
            QRectF(pad + 16.0, 10.0, w - pad * 2 - 56.0, 24.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "Confirm action",
        )

        # Circular countdown arc: 1.0s settle safety arc first, then timeout arc
        settled = confirm.is_settled(now)
        arc_cx = w - pad - 13.0
        arc_cy = 22.0
        arc_r = 10.5
        arc_rect = QRectF(arc_cx - arc_r, arc_cy - arc_r, arc_r * 2.0, arc_r * 2.0)

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_qcolor(_PILL_BORDER, 0.9), 2.2))
        p.drawEllipse(arc_rect)

        if not settled and confirm.settle_seconds > 0:
            frac = min(1.0, max(0.0, confirm.settle_remaining(now) / confirm.settle_seconds))
            arc_color = COLOR_HOLD
            center_txt = f"{max(1, int(math.ceil(confirm.settle_remaining(now))))}"
        else:
            total = max(1.0, confirm.deadline - confirm.created_at)
            frac = min(1.0, max(0.0, confirm.seconds_remaining(now) / total))
            arc_color = COLOR_LANDED
            center_txt = f"{int(math.ceil(confirm.seconds_remaining(now)))}"

        arc_pen = QPen(_qcolor(arc_color, 1.0), 2.4)
        arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(arc_pen)
        p.drawArc(arc_rect, 90 * 16, -int(round(frac * 360.0 * 16.0)))

        p.setFont(self._font_small)
        p.setPen(_qcolor(arc_color, 0.96))
        p.drawText(arc_rect, Qt.AlignmentFlag.AlignCenter, center_txt)

        # Summary text
        fm_body = QFontMetricsF(self._font_detail)
        lines = _wrap_lines(confirm.summary or "Confirm this action?", fm_body, max(80.0, w - pad * 2), max_lines=4)
        line_h = max(18.0, fm_body.height() + 2.0)
        p.setFont(self._font_detail)
        p.setPen(_qcolor(COLOR_TEXT, 0.94))
        ty = 42.0
        for ln in lines:
            p.drawText(QRectF(pad, ty, max(40.0, w - pad * 2), line_h),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, ln)
            ty += line_h

        # Bottom action buttons: Cancel + Approve (emerald #1FA971 after 1.0s settle)
        btn_h = 32.0
        by = h - pad - btn_h
        gap = 10.0
        btn_w = max(50.0, (w - pad * 2 - gap) * 0.5)

        cancel_rect = QRectF(pad, by, btn_w, btn_h)
        cancel_bg = COLOR_BUTTON_HOVER if self._hover_btn == "cancel" else COLOR_BUTTON_BG
        p.setPen(QPen(_qcolor(_PILL_BORDER, 0.95), 1.0))
        p.setBrush(_qcolor(cancel_bg, 0.98))
        p.drawRoundedRect(cancel_rect, 11.0, 11.0)
        p.setFont(self._font_btn)
        p.setPen(_qcolor(COLOR_TEXT, 1.0))
        p.drawText(cancel_rect, Qt.AlignmentFlag.AlignCenter, "Cancel")
        self._btn_boxes["cancel"] = cancel_rect

        approve_rect = QRectF(cancel_rect.right() + gap, by, btn_w, btn_h)
        if settled:
            approve_bg = "#25BE7F" if self._hover_btn == "approve" else COLOR_LANDED
            approve_border = COLOR_LANDED
            approve_fg = "#0B1611"
            approve_txt = "Approve"
            self._btn_boxes["approve"] = approve_rect
        else:
            settle_s = max(0.1, confirm.settle_remaining(now))
            approve_bg = COLOR_BG_SURFACE
            approve_border = _PILL_BORDER
            approve_fg = COLOR_TEXT_MUTED
            approve_txt = f"Approve ({settle_s:.1f}s)"

        p.setPen(QPen(_qcolor(approve_border, 0.98), 1.1))
        p.setBrush(_qcolor(approve_bg, 0.98))
        p.drawRoundedRect(approve_rect, 11.0, 11.0)
        p.setFont(self._font_btn)
        p.setPen(_qcolor(approve_fg, 1.0))
        p.drawText(approve_rect, Qt.AlignmentFlag.AlignCenter, approve_txt)


class QtWindowsOverlay:
    """60 FPS hardware-composited translucent Qt6 Windows overlay adapter."""

    def __init__(
        self,
        on_stop: Callable[[], None],
        on_confirm: Callable[[bool], None],
        exclude_from_capture: bool = True,
        on_start: Callable[[], None] | None = None,
        on_end_app: Callable[[], None] | None = None,
        on_hide_overlay: Callable[[], None] | None = None,
    ) -> None:
        if QApplication.instance() is None:
            raise RuntimeError("QApplication must exist before creating QtWindowsOverlay")

        win32.ensure_dpi_aware()
        self._on_stop = on_stop
        self._on_start = on_start
        self._on_end_app = on_end_app
        self._on_hide_overlay = on_hide_overlay
        self._on_confirm = on_confirm
        self._closed = False
        self._visible = False
        self._confirm_active = False
        self._confirm_seq = 0
        self._applied_visible: bool | None = None
        self._last_tick_ts = time.monotonic()
        self._last_topmost_at = 0.0

        self._state = OverlayState(visible=False, capture_excluded=bool(exclude_from_capture))
        self._state.set_stop_callback(self._handle_stop)

        cx, cy = win32.get_cursor_pos()
        work_area = win32.get_work_area(cx, cy)

        self._ink_win = _InkCanvasWindow()
        self._pill_win = _FloatingPillWindow(self._state)
        self._pill_win._on_start = self._handle_start
        self._pill_win._on_end_app = self._handle_end_app
        self._pill_win._on_hide_overlay = self._handle_hide_overlay
        self._ink_win.set_work_area(work_area)
        self._pill_win.set_work_area(work_area)
        self._ink_win.sync_win32(excluded=exclude_from_capture)
        self._pill_win.sync_win32(excluded=exclude_from_capture)

        self._bridge = _StateWakeBridge()
        self._bridge.wake.connect(self._on_wake, Qt.ConnectionType.QueuedConnection)

        self._timer = QTimer(self._bridge)
        self._timer.setSingleShot(False)
        self._timer.timeout.connect(self._tick)
        self._timer.start(_IDLE_TICK_MS)

    def _handle_stop(self) -> None:
        if self._on_stop is not None:
            self._on_stop()

    def _handle_start(self) -> None:
        if self._on_start is not None:
            self._on_start()

    def _handle_end_app(self) -> None:
        if self._on_end_app is not None:
            self._on_end_app()

    def _handle_hide_overlay(self) -> None:
        if self._on_hide_overlay is not None:
            self._on_hide_overlay()

    def trigger_end_app(self) -> None:
        """Programmatically trigger complete SkyBlitz exit from the overlay."""
        self._handle_end_app()

    def _wake_loop(self) -> None:
        if not self._closed:
            self._bridge.wake.emit()

    def _on_wake(self) -> None:
        if not self._closed:
            self._tick()

    def set_cursor_mode(self, enabled: bool) -> None:
        self._ink_win._cursor_mode = bool(enabled)
        self._ink_win.update()

    def set_visible(self, visible: bool) -> None:
        self._visible = bool(visible)
        effective = self._visible or self._confirm_active
        self._state.set_visible(effective)
        self._apply_visibility(effective)
        self._wake_loop()

    def set_exclude_from_capture(self, exclude: bool) -> None:
        flag = bool(exclude)
        self._state.set_capture_excluded(flag)
        self._ink_win.sync_win32(excluded=flag)
        self._pill_win.sync_win32(excluded=flag)
        self._wake_loop()

    def set_status(self, state: str, text: str | None = None, detail: str = "") -> None:
        norm = str(state or "idle").strip().lower()
        mapped = _STATE_MAP.get(norm, "idle")
        coerced = BuddyState(mapped)
        word = (text or "").strip()
        if word.startswith("SkyBlitz · "):
            word = word[len("SkyBlitz · ") :].strip()
        elif word.startswith("Freefall · "):
            word = word[len("Freefall · ") :].strip()
        if not word:
            word = "Connecting" if norm == "connecting" else ("Offline" if norm == "offline" else STATE_LABELS.get(coerced, "Ready"))
        detail_str = str(detail or "").strip()
        self._pill_win.set_status_info(word, detail_str)
        self._state.set_status(coerced, detail_str or word)
        self._wake_loop()

    def show_confirm(self, summary: str) -> None:
        self._confirm_active = True
        self._confirm_seq += 1
        cid = f"qt-{self._confirm_seq}"
        self._state.show_confirm(
            confirm_id=cid,
            summary=summary,
            timeout=60.0,
            settle_seconds=1.0,
            on_confirm=lambda: self._on_confirm(True),
            on_cancel=lambda: self._on_confirm(False),
        )
        self._state.set_visible(True)
        self._apply_visibility(True)
        self._wake_loop()

    def hide_confirm(self) -> None:
        self._confirm_active = False
        self._state.clear_confirm()
        if not self._visible:
            self._state.set_visible(False)
            self._apply_visibility(False)
        self._wake_loop()

    def set_caption(self, text: str, kind: str = "say") -> None:
        self._state.set_caption(text, kind=kind)
        self._wake_loop()

    def add_draw(self, kind: str, **kwargs: Any) -> None:
        if str(kind or "").strip().lower() == "clear":
            self.clear_draws()
            return
        clean: dict[str, Any] = {}
        if "ttl_ms" in kwargs and "ttl" not in kwargs:
            ttl_ms = kwargs["ttl_ms"]
            if isinstance(ttl_ms, (int, float)) and ttl_ms > 0:
                clean["ttl"] = float(ttl_ms) / 1000.0
        for key, val in kwargs.items():
            if key in _DRAW_FIELDS and val is not None:
                clean[key] = val
        self._state.add_draw(DrawItem(kind=kind, **clean))
        self._wake_loop()

    def add_ripple(self, x: float, y: float, color: str | None = None) -> None:
        self._state.add_ripple(float(x), float(y), color=color)
        self._wake_loop()

    def set_target(self, x: float, y: float, label: str = "") -> None:
        self._state.set_target(float(x), float(y), label=label)
        self._wake_loop()

    def clear_draws(self) -> None:
        self._state.clear_draws()
        self._wake_loop()

    def _apply_visibility(self, visible: bool) -> None:
        if self._closed or visible == self._applied_visible:
            return
        self._applied_visible = visible
        if visible:
            self._ink_win.show()
            self._pill_win.show()
            self._ink_win.sync_win32()
            self._pill_win.sync_win32()
        else:
            self._ink_win.hide()
            self._pill_win.hide()

    def _tick(self) -> None:
        if self._closed:
            return
        now = time.monotonic()
        dt = max(0.001, now - self._last_tick_ts)
        self._last_tick_ts = now

        snap = self._state.snapshot(now)
        self._apply_visibility(snap.visible)
        if not snap.visible:
            if self._timer.interval() != _IDLE_TICK_MS:
                self._timer.setInterval(_IDLE_TICK_MS)
            return

        if snap.target is not None:
            area = win32.get_work_area(int(snap.target.x), int(snap.target.y))
            self._ink_win.set_work_area(area)
            self._pill_win.set_work_area(area)

        flight_anim = self._ink_win.step_flight(snap, now, dt)
        pill_anim = self._pill_win.step_layout(snap, dt)

        self._ink_win.set_snapshot(snap)
        self._ink_win.update()
        self._pill_win.update()

        if (now - self._last_topmost_at) >= _TOPMOST_REFRESH_S:
            self._last_topmost_at = now
            self._ink_win.keep_topmost()
            self._pill_win.keep_topmost()

        has_fading_draw = any(d.remaining_ratio(now) < 1.0 for d in snap.draws)
        has_fading_caption = (
            snap.caption is not None
            and snap.caption.ttl > 0
            and not math.isinf(snap.caption.ttl)
            and (snap.caption.ttl - (now - snap.caption.created_at)) <= 0.6
        )
        is_active_status = snap.status in (
            BuddyState.LISTENING,
            BuddyState.THINKING,
            BuddyState.WORKING,
        )
        target_pulsing = snap.target is not None and snap.status != BuddyState.IDLE
        needs_fast = (
            flight_anim
            or pill_anim
            or bool(snap.ripples)
            or bool(snap.draws)
            or has_fading_draw
            or has_fading_caption
            or snap.confirm is not None
            or is_active_status
            or target_pulsing
            or snap.mic_active
        )
        desired_ms = _ACTIVE_TICK_MS if needs_fast else _IDLE_TICK_MS
        if self._timer.interval() != desired_ms:
            self._timer.setInterval(desired_ms)

    def destroy(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._timer.stop()
        self._pill_win._allow_close_app = False
        for win in (self._ink_win, self._pill_win):
            try:
                win.hide()
                win.close()
                win.deleteLater()
            except Exception:
                pass

    close = destroy


__all__ = ["QtWindowsOverlay"]
