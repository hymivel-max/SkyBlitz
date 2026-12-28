"""Flicker-free Tkinter + Win32 overlay windows for SkyBlitz.

Attaches three lightweight ``tk.Toplevel`` windows to the caller's existing
``tk.Tk`` root (never creates a second Tk root):
  1. Click-through HUD/ink canvas across the active monitor work area.
  2. Interactive non-activating floating status pill + confirm card.
  3. Transient click-through caption/transcript toast banner.
"""

from __future__ import annotations

import math
import time
import tkinter as tk
import tkinter.font as tkfont
from typing import Any, Callable

from . import win32
from .state import (
    BuddyState,
    COLOR_BG_PILL,
    COLOR_BG_SURFACE,
    COLOR_BORDER,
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

# Distinct near-black chroma key so dark UI surfaces (#14161A) never punch through
_CHROMA_KEY = "#010203"
_INK_FONT_FAMILY = "Segoe UI"
_ACTIVE_TICK_MS = 24  # ~42 Hz during animations / ripples / fades
_IDLE_TICK_MS = 140   # ~7 Hz while static
_TOPMOST_REFRESH_S = 2.0
_EDGE_MARGIN = 16


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    c = hex_color.lstrip("#")
    if len(c) != 6:
        return (255, 98, 51)
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))


def _blend_hex(fg: str, bg: str, alpha: float) -> str:
    a = max(0.0, min(1.0, alpha))
    r1, g1, b1 = _hex_to_rgb(fg)
    r2, g2, b2 = _hex_to_rgb(bg)
    r = int(r1 * a + r2 * (1.0 - a))
    g = int(g1 * a + g2 * (1.0 - a))
    b = int(b1 * a + b2 * (1.0 - a))
    return f"#{r:02X}{g:02X}{b:02X}"


def _rounded_rect_points(x1: float, y1: float, x2: float, y2: float, radius: float) -> list[float]:
    r = max(0.0, min(radius, (x2 - x1) * 0.5, (y2 - y1) * 0.5))
    if r <= 0.5:
        return [x1, y1, x2, y1, x2, y2, x1, y2]
    return [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]


def _draw_rounded_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    *,
    fill: str = "",
    outline: str = "",
    width: float = 1.0,
    tags: str | tuple[str, ...] = (),
) -> int:
    pts = _rounded_rect_points(x1, y1, x2, y2, radius)
    return canvas.create_polygon(
        pts,
        smooth=True,
        splinesteps=12,
        fill=fill,
        outline=outline,
        width=width,
        tags=tags,
    )


def _format_elapsed(seconds: float) -> str:
    total = max(0, int(seconds))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def _wrap_text(text: str, font_obj: tkfont.Font, max_width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current = words[0]
        for word in words[1:]:
            candidate = f"{current} {word}"
            if font_obj.measure(candidate) <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines or [""]


class WindowsOverlay:
    """Manages the Windows click-through HUD canvas, status pill, and caption toast."""

    def __init__(
        self,
        root: tk.Misc,
        state: OverlayState | None = None,
        *,
        on_stop: Callable[[], Any] | None = None,
        cursor_dot: bool = True,
        auto_start: bool = True,
    ) -> None:
        self._root = root
        self.state = state if state is not None else OverlayState()
        if on_stop is not None:
            self.state.set_stop_callback(on_stop)
        self._show_cursor_dot = bool(cursor_dot)

        self._closed = False
        self._after_id: str | None = None
        self._last_topmost_at = 0.0
        self._applied_visible: bool | None = None
        self._applied_excluded: bool | None = None

        # Active monitor work area
        win32.ensure_dpi_aware()
        cx, cy = win32.get_cursor_pos()
        self._work_area = win32.get_work_area(cx, cy)

        # Custom drag position for the floating pill (None = default bottom-right anchor)
        self._pill_pos: tuple[int, int] | None = None
        self._drag_origin: tuple[int, int, int, int] | None = None
        self._pill_size = (240, 44)
        self._caption_size = (0, 0)

        # Cursor interpolation state
        self._dot_x: float | None = None
        self._dot_y: float | None = None

        # Signature caches to avoid needless canvas redraws
        self._ink_sig: Any = None
        self._pill_sig: Any = None
        self._caption_sig: Any = None
        self._hover_btn: str | None = None
        self._btn_boxes: dict[str, tuple[float, float, float, float]] = {}

        # Reusable fonts
        self._font_label = tkfont.Font(root=root, family=_INK_FONT_FAMILY, size=9, weight="bold")
        self._font_body = tkfont.Font(root=root, family=_INK_FONT_FAMILY, size=9)
        self._font_step = tkfont.Font(root=root, family=_INK_FONT_FAMILY, size=9, weight="bold")
        self._font_small = tkfont.Font(root=root, family=_INK_FONT_FAMILY, size=8)
        self._font_pill = tkfont.Font(root=root, family=_INK_FONT_FAMILY, size=10, weight="bold")

        # Create overlay Toplevel windows attached to the caller's Tk root
        self._ink_win, self._ink_canvas = self._create_overlay_window(click_through=True)
        self._pill_win, self._pill_canvas = self._create_overlay_window(click_through=False)
        self._caption_win, self._caption_canvas = self._create_overlay_window(click_through=True)

        self._ink_hwnd = 0
        self._pill_hwnd = 0
        self._caption_hwnd = 0

        self._apply_geometry_ink(self._work_area)
        self._bind_pill_events()
        self._sync_win32_styles(force=True)

        if auto_start:
            self._schedule_tick(16)

    def _create_overlay_window(self, *, click_through: bool) -> tuple[tk.Toplevel, tk.Canvas]:
        win = tk.Toplevel(self._root)
        win.withdraw()
        win.overrideredirect(True)
        win.configure(bg=_CHROMA_KEY)
        win.attributes("-topmost", True)
        if win32.IS_WINDOWS:
            try:
                win.attributes("-transparentcolor", _CHROMA_KEY)
            except tk.TclError:
                pass
        canvas = tk.Canvas(
            win,
            bg=_CHROMA_KEY,
            highlightthickness=0,
            bd=0,
            cursor="arrow" if not click_through else "",
        )
        canvas.pack(fill="both", expand=True)
        return win, canvas

    def _sync_win32_styles(self, *, force: bool = False) -> None:
        if not win32.IS_WINDOWS or self._closed:
            return
        try:
            self._ink_win.update_idletasks()
            self._pill_win.update_idletasks()
            self._caption_win.update_idletasks()
        except tk.TclError:
            return

        ink_hwnd = win32.get_hwnd_from_tk(self._ink_win)
        pill_hwnd = win32.get_hwnd_from_tk(self._pill_win)
        caption_hwnd = win32.get_hwnd_from_tk(self._caption_win)
        changed_hwnd = (
            ink_hwnd != self._ink_hwnd
            or pill_hwnd != self._pill_hwnd
            or caption_hwnd != self._caption_hwnd
        )
        self._ink_hwnd = ink_hwnd
        self._pill_hwnd = pill_hwnd
        self._caption_hwnd = caption_hwnd

        if force or changed_hwnd:
            win32.make_click_through(self._ink_hwnd)
            win32.make_interactive_overlay(self._pill_hwnd)
            win32.make_click_through(self._caption_hwnd)

        excluded = self.state.capture_excluded
        if force or changed_hwnd or excluded != self._applied_excluded:
            for hwnd in (self._ink_hwnd, self._pill_hwnd, self._caption_hwnd):
                win32.set_exclude_from_capture(hwnd, excluded)
            self._applied_excluded = excluded

    def _apply_geometry_ink(self, area: tuple[int, int, int, int]) -> None:
        left, top, right, bottom = area
        w = max(1, right - left)
        h = max(1, bottom - top)
        self._work_area = area
        self._ink_win.geometry(f"{w}x{h}+{left}+{top}")
        self._ink_sig = None

    def _bind_pill_events(self) -> None:
        c = self._pill_canvas
        c.bind("<Motion>", self._on_pill_motion)
        c.bind("<Leave>", self._on_pill_leave)
        c.bind("<ButtonPress-1>", self._on_pill_press)
        c.bind("<B1-Motion>", self._on_pill_drag)
        c.bind("<ButtonRelease-1>", self._on_pill_release)

    def _hit_button(self, x: float, y: float) -> str | None:
        for name, (x1, y1, x2, y2) in self._btn_boxes.items():
            if x1 <= x <= x2 and y1 <= y <= y2:
                return name
        return None

    def _on_pill_motion(self, event: tk.Event) -> None:
        hit = self._hit_button(event.x, event.y)
        if hit != self._hover_btn:
            self._hover_btn = hit
            self._pill_sig = None
            try:
                self._pill_canvas.configure(cursor="hand2" if hit else "fleur")
            except tk.TclError:
                pass

    def _on_pill_leave(self, _event: tk.Event) -> None:
        if self._hover_btn is not None:
            self._hover_btn = None
            self._pill_sig = None

    def _on_pill_press(self, event: tk.Event) -> None:
        hit = self._hit_button(event.x, event.y)
        if hit == "stop":
            self.state.trigger_stop()
            return
        if hit == "cancel":
            self.state.cancel_confirm()
            return
        if hit == "now":
            self.state.approve_confirm()
            return
        self._drag_origin = (
            event.x_root,
            event.y_root,
            self._pill_win.winfo_x(),
            self._pill_win.winfo_y(),
        )

    def _on_pill_drag(self, event: tk.Event) -> None:
        if self._drag_origin is None:
            return
        ox, oy, wx, wy = self._drag_origin
        nx = wx + (event.x_root - ox)
        ny = wy + (event.y_root - oy)
        left, top, right, bottom = self._work_area
        pw, ph = self._pill_size
        nx = max(left + 4, min(right - pw - 4, nx))
        ny = max(top + 4, min(bottom - ph - 4, ny))
        self._pill_pos = (nx, ny)
        self._pill_win.geometry(f"+{nx}+{ny}")
        self._place_caption()

    def _on_pill_release(self, _event: tk.Event) -> None:
        self._drag_origin = None

    def _schedule_tick(self, delay_ms: int) -> None:
        if self._closed:
            return
        if self._after_id is not None:
            try:
                self._root.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        try:
            self._after_id = self._root.after(max(8, int(delay_ms)), self._tick)
        except tk.TclError:
            self._closed = True

    def start(self) -> None:
        """Start the adaptive Tk render loop if not already running."""
        if not self._closed and self._after_id is None:
            self._schedule_tick(16)

    def _set_visible(self, visible: bool, has_caption: bool) -> None:
        if visible != self._applied_visible:
            self._applied_visible = visible
            if visible:
                self._ink_win.deiconify()
                self._pill_win.deiconify()
                if has_caption:
                    self._caption_win.deiconify()
                self._sync_win32_styles(force=True)
            else:
                self._ink_win.withdraw()
                self._pill_win.withdraw()
                self._caption_win.withdraw()
                return
        if visible:
            try:
                cap_mapped = self._caption_win.winfo_viewable()
                if has_caption and not cap_mapped:
                    self._caption_win.deiconify()
                    win32.make_click_through(win32.get_hwnd_from_tk(self._caption_win))
                    win32.set_exclude_from_capture(
                        win32.get_hwnd_from_tk(self._caption_win),
                        self.state.capture_excluded,
                    )
                elif not has_caption and cap_mapped:
                    self._caption_win.withdraw()
            except tk.TclError:
                pass

    def _tick(self) -> None:
        self._after_id = None
        if self._closed:
            return
        try:
            now = time.monotonic()
            snap = self.state.snapshot(now)

            if snap.capture_excluded != self._applied_excluded:
                self._sync_win32_styles(force=False)

            if not snap.visible:
                self._set_visible(False, False)
                self._schedule_tick(_IDLE_TICK_MS)
                return

            # Follow the monitor holding the target (if any), keeping ink bounds tight
            if snap.target is not None:
                area = win32.get_work_area(int(snap.target.x), int(snap.target.y))
                if area != self._work_area:
                    self._apply_geometry_ink(area)
                    self._place_pill()
                    self._place_caption()

            self._set_visible(True, snap.caption is not None)

            animating = self._update_cursor_dot(snap, now)
            self._render_ink(snap, now)
            self._render_pill(snap, now)
            self._render_caption(snap, now)

            if (now - self._last_topmost_at) >= _TOPMOST_REFRESH_S:
                self._last_topmost_at = now
                for hwnd in (self._ink_hwnd, self._pill_hwnd, self._caption_hwnd):
                    win32.keep_topmost(hwnd)

            has_fading_draw = any(d.remaining_ratio(now) < 1.0 for d in snap.draws)
            target_pulsing = (
                self._show_cursor_dot
                and snap.target is not None
                and snap.status != BuddyState.IDLE
            )
            is_active_status = snap.status in (
                BuddyState.LISTENING,
                BuddyState.THINKING,
                BuddyState.WORKING,
            )
            needs_fast = (
                animating
                or bool(snap.ripples)
                or has_fading_draw
                or target_pulsing
                or snap.confirm is not None
                or is_active_status
            )
            self._schedule_tick(_ACTIVE_TICK_MS if needs_fast else _IDLE_TICK_MS)
        except tk.TclError:
            self.close()

    def _update_cursor_dot(self, snap: OverlaySnapshot, now: float) -> bool:
        target = snap.target
        if target is None or not self._show_cursor_dot:
            self._dot_x = None
            self._dot_y = None
            return False
        tx, ty = target.x, target.y
        if self._dot_x is None or self._dot_y is None:
            self._dot_x, self._dot_y = tx, ty
            return False
        dx = tx - self._dot_x
        dy = ty - self._dot_y
        dist = math.hypot(dx, dy)
        if dist < 0.6:
            self._dot_x, self._dot_y = tx, ty
            return False
        # Smooth spring-like approach
        factor = 0.36
        self._dot_x += dx * factor
        self._dot_y += dy * factor
        return True

    def _render_ink(self, snap: OverlaySnapshot, now: float) -> None:
        ox, oy = self._work_area[0], self._work_area[1]
        pulse = 0.5 + 0.5 * math.sin(now * 6.0)
        has_fading_draw = any(d.remaining_ratio(now) < 1.0 for d in snap.draws)
        target_pulsing = (
            self._show_cursor_dot
            and snap.target is not None
            and snap.status != BuddyState.IDLE
        )
        anim_phase = int(now * 24) if (snap.ripples or has_fading_draw or target_pulsing) else 0
        dot_sig = (
            None
            if self._dot_x is None or self._dot_y is None
            else (round(self._dot_x, 1), round(self._dot_y, 1))
        )
        sig = (
            snap.version,
            anim_phase,
            dot_sig,
            snap.status,
            bool(snap.draws),
            bool(snap.ripples),
            ox,
            oy,
        )
        if sig == self._ink_sig:
            return
        self._ink_sig = sig

        c = self._ink_canvas
        c.delete("all")

        # 1. Persistent/TTL drawing items
        for item in snap.draws:
            self._paint_draw_item(c, item, ox, oy, now)

        # 2. Click ripple animations
        for ripple in snap.ripples:
            p = ripple.progress(now)
            if p >= 1.0:
                continue
            ease = 1.0 - (1.0 - p) ** 3
            cx = ripple.x - ox
            cy = ripple.y - oy
            rad = 6.0 + (ripple.max_radius - 6.0) * ease
            w = max(1.0, 3.6 * (1.0 - p))
            col = _blend_hex(ripple.color, "#F4F6FA", 1.0 - p * 0.45) if p > 0.6 else ripple.color
            c.create_oval(cx - rad, cy - rad, cx + rad, cy + rad, outline=col, width=w)
            if p < 0.65:
                inner_r = rad * 0.58
                c.create_oval(
                    cx - inner_r,
                    cy - inner_r,
                    cx + inner_r,
                    cy + inner_r,
                    outline=ripple.color,
                    width=max(1.0, 2.0 * (1.0 - p)),
                )

        # 3. Floating Drop cursor indicator
        if self._show_cursor_dot and snap.target is not None and self._dot_x is not None and self._dot_y is not None:
            dx = self._dot_x - ox
            dy = self._dot_y - oy
            accent = STATE_COLORS.get(snap.status, COLOR_CANOPY)
            ring_r = 12.0 + 3.5 * pulse if snap.status != BuddyState.IDLE else 11.0
            # Outer dark halo ring for contrast over any wallpaper or window
            c.create_oval(
                dx - ring_r - 1.5,
                dy - ring_r - 1.5,
                dx + ring_r + 1.5,
                dy + ring_r + 1.5,
                outline=COLOR_BG_PILL,
                width=4.0,
            )
            c.create_oval(
                dx - ring_r,
                dy - ring_r,
                dx + ring_r,
                dy + ring_r,
                outline=accent,
                width=2.2,
            )
            c.create_oval(
                dx - 4.5,
                dy - 4.5,
                dx + 4.5,
                dy + 4.5,
                fill=accent,
                outline=COLOR_BG_PILL,
                width=1.5,
            )
            if snap.target.label:
                self._paint_tag(c, dx + 18, dy - 12, snap.target.label, accent)

    def _paint_draw_item(
        self,
        c: tk.Canvas,
        item: DrawItem,
        ox: int,
        oy: int,
        now: float,
    ) -> None:
        ratio = item.remaining_ratio(now)
        if ratio <= 0.0:
            return
        stroke_w = max(1.0, item.width * (0.45 + 0.55 * ratio))
        color = item.color
        kind = item.kind

        if kind in ("box", "highlight"):
            x1 = item.x - ox
            y1 = item.y - oy
            x2 = x1 + item.w
            y2 = y1 + item.h
            if x2 <= x1 or y2 <= y1:
                return
            rad = min(10.0, item.w * 0.16, item.h * 0.16)
            _draw_rounded_rect(c, x1, y1, x2, y2, rad, outline=COLOR_BG_PILL, width=stroke_w + 2.4)
            _draw_rounded_rect(c, x1, y1, x2, y2, rad, outline=color, width=stroke_w)
            # Crisp corner accent ticks
            tk_len = min(14.0, item.w * 0.25, item.h * 0.25)
            for cx, cy, sx, sy in (
                (x1, y1, 1, 1),
                (x2, y1, -1, 1),
                (x1, y2, 1, -1),
                (x2, y2, -1, -1),
            ):
                c.create_line(cx, cy, cx + sx * tk_len, cy, fill=color, width=stroke_w + 1.0)
                c.create_line(cx, cy, cx, cy + sy * tk_len, fill=color, width=stroke_w + 1.0)
            if item.label:
                tag_y = y1 - 24 if y1 > 28 else y2 + 6
                self._paint_tag(c, x1, tag_y, item.label, color)

        elif kind == "circle":
            cx = item.x - ox
            cy = item.y - oy
            r = max(4.0, item.r)
            c.create_oval(
                cx - r, cy - r, cx + r, cy + r,
                outline=COLOR_BG_PILL, width=stroke_w + 2.4,
            )
            c.create_oval(
                cx - r, cy - r, cx + r, cy + r,
                outline=color, width=stroke_w,
            )
            if item.label:
                self._paint_tag(c, cx + r + 8, cy - 11, item.label, color)

        elif kind == "line":
            x1, y1 = item.x1 - ox, item.y1 - oy
            x2, y2 = item.x2 - ox, item.y2 - oy
            c.create_line(x1, y1, x2, y2, fill=COLOR_BG_PILL, width=stroke_w + 2.4, capstyle="round")
            c.create_line(x1, y1, x2, y2, fill=color, width=stroke_w, capstyle="round")

        elif kind == "arrow":
            x1, y1 = item.x1 - ox, item.y1 - oy
            x2, y2 = item.x2 - ox, item.y2 - oy
            c.create_line(
                x1, y1, x2, y2,
                fill=COLOR_BG_PILL,
                width=stroke_w + 2.4,
                arrow="last",
                arrowshape=(14, 16, 6),
                capstyle="round",
            )
            c.create_line(
                x1, y1, x2, y2,
                fill=color,
                width=stroke_w,
                arrow="last",
                arrowshape=(12, 14, 5),
                capstyle="round",
            )
            if item.label:
                mx = (x1 + x2) * 0.5 + 8
                my = (y1 + y2) * 0.5 - 12
                self._paint_tag(c, mx, my, item.label, color)

        elif kind == "step":
            cx = item.x - ox
            cy = item.y - oy
            badge_r = 13.0
            c.create_oval(
                cx - badge_r - 1.5, cy - badge_r - 1.5,
                cx + badge_r + 1.5, cy + badge_r + 1.5,
                fill=COLOR_BG_PILL, outline=COLOR_BG_PILL,
            )
            c.create_oval(
                cx - badge_r, cy - badge_r,
                cx + badge_r, cy + badge_r,
                fill=color, outline=COLOR_TEXT, width=1.4,
            )
            c.create_text(
                cx, cy,
                text=str(item.step),
                fill=COLOR_BG_PILL,
                font=self._font_step,
            )
            if item.label:
                self._paint_tag(c, cx + badge_r + 8, cy - 11, item.label, color)

        elif kind in ("label", "text"):
            text = item.text or item.label
            if not text:
                return
            self._paint_tag(c, item.x - ox, item.y - oy, text, color)

    def _paint_tag(self, c: tk.Canvas, x: float, y: float, text: str, accent: str) -> None:
        tw = self._font_label.measure(text)
        pad_x = 8
        h = 22
        w = max(28, tw + pad_x * 2 + 6)
        _draw_rounded_rect(
            c, x, y, x + w, y + h, 7,
            fill=COLOR_BG_PILL,
            outline=accent,
            width=1.4,
        )
        c.create_oval(x + 7, y + 8, x + 12, y + 13, fill=accent, outline="")
        c.create_text(
            x + 17, y + h * 0.5,
            anchor="w",
            text=text,
            fill=COLOR_TEXT,
            font=self._font_label,
        )

    def _place_pill(self) -> None:
        left, top, right, bottom = self._work_area
        pw, ph = self._pill_size
        if self._pill_pos is None:
            x = right - pw - _EDGE_MARGIN
            y = bottom - ph - _EDGE_MARGIN
        else:
            x, y = self._pill_pos
            x = max(left + 4, min(right - pw - 4, x))
            y = max(top + 4, min(bottom - ph - 4, y))
        self._pill_win.geometry(f"{pw}x{ph}+{x}+{y}")

    def _render_pill(self, snap: OverlaySnapshot, now: float) -> None:
        confirm = snap.confirm
        accent = STATE_COLORS.get(snap.status, COLOR_CANOPY)
        status_text = snap.status_label or STATE_LABELS.get(snap.status, "Ready")
        show_elapsed = snap.status in (
            BuddyState.LISTENING,
            BuddyState.THINKING,
            BuddyState.WORKING,
            BuddyState.WAITING,
            BuddyState.PAUSED,
        )
        elapsed_str = _format_elapsed(now - snap.status_since) if show_elapsed else ""
        pulse_bucket = int(now * 6) % 12 if show_elapsed else 0

        confirm_sig: Any = None
        if confirm is not None:
            confirm_sig = (
                confirm.confirm_id,
                confirm.summary,
                int(math.ceil(confirm.seconds_remaining(now))),
                confirm.is_settled(now),
                int(math.ceil(confirm.settle_remaining(now))),
            )

        sig = (
            snap.status,
            status_text,
            elapsed_str,
            snap.mic_active,
            pulse_bucket,
            self._hover_btn,
            confirm_sig,
            self._work_area,
        )
        if sig == self._pill_sig:
            return
        self._pill_sig = sig

        c = self._pill_canvas
        c.delete("all")
        self._btn_boxes.clear()

        if confirm is not None:
            self._paint_confirm_card(c, confirm, now)
        else:
            self._paint_status_pill(c, snap, accent, status_text, elapsed_str, now)

        self._place_pill()
        self._place_caption()

    def _paint_status_pill(
        self,
        c: tk.Canvas,
        snap: OverlaySnapshot,
        accent: str,
        status_text: str,
        elapsed_str: str,
        now: float,
    ) -> None:
        status_w = self._font_pill.measure(status_text)
        elapsed_w = self._font_small.measure(elapsed_str) + 10 if elapsed_str else 0
        mic_w = 18 if snap.mic_active else 0
        stop_w = 52
        pw = max(196, min(380, 34 + status_w + elapsed_w + mic_w + stop_w + 18))
        ph = 44
        self._pill_size = (pw, ph)

        _draw_rounded_rect(
            c, 1, 1, pw - 2, ph - 2, 20,
            fill=COLOR_BG_PILL,
            outline=COLOR_BORDER,
            width=1.4,
        )

        # Pulsing state indicator dot
        dot_x = 20
        dot_y = ph * 0.5
        if snap.status in (BuddyState.LISTENING, BuddyState.THINKING, BuddyState.WORKING):
            pulse = 0.5 + 0.5 * math.sin(now * 6.5)
            halo_r = 7.0 + 2.5 * pulse
            c.create_oval(
                dot_x - halo_r, dot_y - halo_r, dot_x + halo_r, dot_y + halo_r,
                outline=accent, width=1.4,
            )
        c.create_oval(dot_x - 4.8, dot_y - 4.8, dot_x + 4.8, dot_y + 4.8, fill=accent, outline="")

        # Status text
        text_x = 34
        c.create_text(
            text_x, dot_y,
            anchor="w",
            text=status_text,
            fill=COLOR_TEXT,
            font=self._font_pill,
        )

        cursor_x = pw - 10

        # Clickable Stop button
        bx2 = cursor_x
        bx1 = bx2 - stop_w
        by1, by2 = 8, ph - 8
        stop_bg = COLOR_CUTAWAY if self._hover_btn == "stop" else COLOR_BUTTON_BG
        stop_fg = COLOR_TEXT
        _draw_rounded_rect(
            c, bx1, by1, bx2, by2, 13,
            fill=stop_bg,
            outline=COLOR_CUTAWAY if self._hover_btn == "stop" else COLOR_BORDER,
            width=1.0,
        )
        c.create_text((bx1 + bx2) * 0.5, dot_y, text="Stop", fill=stop_fg, font=self._font_label)
        self._btn_boxes["stop"] = (bx1, by1, bx2, by2)
        cursor_x = bx1 - 8

        # Elapsed timer
        if elapsed_str:
            c.create_text(
                cursor_x, dot_y,
                anchor="e",
                text=elapsed_str,
                fill=COLOR_TEXT_MUTED,
                font=self._font_small,
            )
            cursor_x -= elapsed_w

        # Mic activity bars
        if snap.mic_active:
            bar_base_x = cursor_x - 10
            for idx in range(3):
                phase = math.sin(now * 9.0 + idx * 1.1)
                bh = 5.0 + 6.0 * (0.5 + 0.5 * phase)
                bx = bar_base_x + idx * 4.5
                c.create_line(
                    bx, dot_y - bh * 0.5, bx, dot_y + bh * 0.5,
                    fill=COLOR_SKY, width=2.0, capstyle="round",
                )

    def _paint_confirm_card(self, c: tk.Canvas, confirm: ConfirmState, now: float) -> None:
        pw = 336
        pad = 14
        summary_lines = _wrap_text(confirm.summary or "Confirm this action?", self._font_body, pw - pad * 2)
        summary_lines = summary_lines[:4]
        line_h = 18
        body_h = max(24, len(summary_lines) * line_h)
        ph = 36 + body_h + 52
        self._pill_size = (pw, ph)

        _draw_rounded_rect(
            c, 1, 1, pw - 2, ph - 2, 16,
            fill=COLOR_BG_PILL,
            outline=COLOR_HOLD,
            width=1.6,
        )

        # Header row
        c.create_oval(pad, 15, pad + 10, 25, fill=COLOR_HOLD, outline="")
        c.create_text(
            pad + 17, 20,
            anchor="w",
            text="Confirm action",
            fill=COLOR_TEXT,
            font=self._font_pill,
        )
        rem = int(math.ceil(confirm.seconds_remaining(now)))
        c.create_text(
            pw - pad, 20,
            anchor="e",
            text=f"{rem}s",
            fill=COLOR_HOLD if rem <= 5 else COLOR_TEXT_MUTED,
            font=self._font_label,
        )

        # Summary text
        ty = 38
        for line in summary_lines:
            c.create_text(pad, ty, anchor="nw", text=line, fill=COLOR_TEXT, font=self._font_body)
            ty += line_h

        # Buttons row
        by2 = ph - 12
        by1 = by2 - 30
        btn_gap = 10
        btn_w = (pw - pad * 2 - btn_gap) * 0.5

        # Cancel button (always active)
        cx1, cx2 = pad, pad + btn_w
        cancel_bg = COLOR_BUTTON_HOVER if self._hover_btn == "cancel" else COLOR_BUTTON_BG
        _draw_rounded_rect(c, cx1, by1, cx2, by2, 10, fill=cancel_bg, outline=COLOR_BORDER, width=1.0)
        c.create_text((cx1 + cx2) * 0.5, (by1 + by2) * 0.5, text="Cancel", fill=COLOR_TEXT, font=self._font_label)
        self._btn_boxes["cancel"] = (cx1, by1, cx2, by2)

        # Now button (disabled during anti-self-approval settle window)
        nx1, nx2 = cx2 + btn_gap, pw - pad
        settled = confirm.is_settled(now)
        if settled:
            now_bg = COLOR_CANOPY if self._hover_btn != "now" else "#FF784F"
            now_fg = COLOR_BG_PILL
            now_text = "Now"
            self._btn_boxes["now"] = (nx1, by1, nx2, by2)
        else:
            settle_s = int(math.ceil(confirm.settle_remaining(now)))
            now_bg = COLOR_BG_SURFACE
            now_fg = COLOR_TEXT_MUTED
            now_text = f"Wait ({settle_s}s)"
        _draw_rounded_rect(
            c, nx1, by1, nx2, by2, 10,
            fill=now_bg,
            outline=COLOR_CANOPY if settled else COLOR_BORDER,
            width=1.0,
        )
        c.create_text((nx1 + nx2) * 0.5, (by1 + by2) * 0.5, text=now_text, fill=now_fg, font=self._font_label)

    def _place_caption(self) -> None:
        cw, ch = self._caption_size
        if cw <= 0 or ch <= 0:
            return
        left, top, right, bottom = self._work_area
        pw, ph = self._pill_size
        if self._pill_pos is None:
            px = right - pw - _EDGE_MARGIN
            py = bottom - ph - _EDGE_MARGIN
        else:
            px, py = self._pill_pos
        x = max(left + _EDGE_MARGIN, min(right - cw - _EDGE_MARGIN, px + pw - cw))
        y = py - ch - 10
        if y < top + _EDGE_MARGIN:
            y = min(bottom - ch - _EDGE_MARGIN, py + ph + 10)
        self._caption_win.geometry(f"{cw}x{ch}+{x}+{y}")

    def _render_caption(self, snap: OverlaySnapshot, _now: float) -> None:
        cap = snap.caption
        if cap is None:
            self._caption_sig = None
            return
        sig = (cap.text, cap.kind, self._pill_size, self._work_area)
        if sig == self._caption_sig:
            return
        self._caption_sig = sig

        accent_map = {
            "hear": COLOR_SKY,
            "say": COLOR_CANOPY,
            "info": COLOR_LANDED,
            "error": COLOR_CUTAWAY,
        }
        accent = accent_map.get(cap.kind, COLOR_CANOPY)
        max_w = 400
        pad_x = 14
        pad_y = 9
        lines = _wrap_text(cap.text, self._font_body, max_w - pad_x * 2 - 8)[:4]
        text_w = max((self._font_body.measure(line) for line in lines), default=40)
        cw = min(max_w, max(120, text_w + pad_x * 2 + 10))
        line_h = 18
        ch = pad_y * 2 + len(lines) * line_h
        self._caption_size = (cw, ch)

        c = self._caption_canvas
        c.delete("all")
        _draw_rounded_rect(
            c, 1, 1, cw - 2, ch - 2, 12,
            fill=COLOR_BG_PILL,
            outline=COLOR_BORDER,
            width=1.2,
        )
        # Left accent bar
        c.create_line(9, 10, 9, ch - 10, fill=accent, width=3.0, capstyle="round")
        ty = pad_y
        for line in lines:
            c.create_text(
                pad_x + 5, ty,
                anchor="nw",
                text=line,
                fill=COLOR_TEXT,
                font=self._font_body,
            )
            ty += line_h
        self._place_caption()

    def close(self) -> None:
        """Stop timers and destroy all overlay Toplevel windows safely."""
        if self._closed:
            return
        self._closed = True
        if self._after_id is not None:
            try:
                self._root.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        for win in (self._ink_win, self._pill_win, self._caption_win):
            try:
                win.destroy()
            except tk.TclError:
                pass

    destroy = close


__all__ = ["WindowsOverlay"]
