"""Independent SkyBlitz cursor controller, command parser, and event bus.

Provides ``SkyBlitzCursor`` — a standalone, thread-safe cursor controller for
Windows (with injectable mock backends for tests) supporting:
- ``move_to(x, y)`` and ``move_by(dx, dy)`` (instant or smooth flight)
- ``click(x, y)`` (left click)
- ``right_click(x, y)`` (context click)
- ``double_click(x, y)`` (double left click)
- ``scroll(dx, dy, x, y)`` and ``scroll_direction(direction, amount, x, y)``

When integrated with ``QtFreefallApp`` and ``fast_actions.py``, cursor commands
from typed prompts, Live voice transcripts, or the GUI Cursor Control Pad execute
locally in under 15 ms with live overlay reticle and color-coded ripple feedback.
"""

from __future__ import annotations

import ctypes
import math
import re
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from ..act.events import OSEvent

# Virtual-screen Win32 metrics
_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79

_DEFAULT_MOVE_STEP_PX = 120
_DEFAULT_SCROLL_LINES = 5
_DOUBLE_CLICK_GAP_MS = 15
_DEFAULT_ACCELERATION = 1.35


class CursorBackend(Protocol):
    """Minimal backend protocol matching ``freefall.act.windows.WindowsBackend``."""

    def post(self, e: OSEvent) -> None: ...


@dataclass(frozen=True)
class CursorEvent:
    """Published whenever ``SkyBlitzCursor`` executes an action."""

    action: str  # move | click | right_click | double_click | scroll | toggle
    x: float
    y: float
    dx: int = 0
    dy: int = 0
    button: str = "left"
    label: str = ""
    ok: bool = True
    detail: str = ""


@dataclass(frozen=True)
class CursorResult:
    """Result returned by ``SkyBlitzCursor`` methods and command execution."""

    matched: bool
    ok: bool
    action: str
    x: float
    y: float
    summary: str
    detail: str = ""
    elapsed_ms: float = 0.0


def _read_virtual_bounds() -> tuple[int, int, int, int]:
    """Return ``(left, top, width, height)`` in physical pixels."""
    if sys.platform != "win32":
        return (0, 0, 1920, 1080)
    try:
        user32 = ctypes.windll.user32
        left = int(user32.GetSystemMetrics(_SM_XVIRTUALSCREEN))
        top = int(user32.GetSystemMetrics(_SM_YVIRTUALSCREEN))
        width = max(1, int(user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN)))
        height = max(1, int(user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN)))
        return (left, top, width, height)
    except Exception:
        return (0, 0, 1920, 1080)


def _read_dpi_scale() -> float:
    """Return primary display DPI scale factor (1.0 at 96 DPI, 1.5 at 144 DPI)."""
    if sys.platform != "win32":
        return 1.0
    try:
        user32 = ctypes.windll.user32
        fn = getattr(user32, "GetDpiForSystem", None)
        if fn is not None:
            dpi = int(fn())
            if dpi >= 96:
                return max(1.0, min(4.0, dpi / 96.0))
    except Exception:
        pass
    return 1.0
def _read_os_cursor_pos() -> tuple[float, float] | None:
    """Return current OS cursor ``(x, y)`` via Win32 ``GetCursorPos``."""
    if sys.platform != "win32":
        return None
    try:
        pt = wintypes.POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return (float(pt.x), float(pt.y))
    except Exception:
        pass
    return None


class _NoOpBackend:
    """Fallback backend when running off-Windows without a custom backend."""

    def post(self, e: OSEvent) -> None:  # noqa: ARG002
        return


class SkyBlitzCursor:
    """Standalone, thread-safe cursor controller with persistent coordinates."""

    def __init__(
        self,
        backend: CursorBackend | None = None,
        bounds_provider: Callable[[], tuple[int, int, int, int]] | None = None,
        cursor_pos_provider: Callable[[], tuple[float, float] | None] | None = None,
        dpi_provider: Callable[[], float] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._backend: CursorBackend | None = backend
        self._bounds_provider = bounds_provider or _read_virtual_bounds
        self._cursor_pos_provider = cursor_pos_provider or _read_os_cursor_pos
        self._dpi_provider = dpi_provider or _read_dpi_scale
        self._x: float | None = None
        self._y: float | None = None
        self._last_os_pos: tuple[float, float] | None = None
        self._enabled: bool = True
        self._auto_dpi: bool = True
        self._acceleration: float = _DEFAULT_ACCELERATION
        self._step_px: int = _DEFAULT_MOVE_STEP_PX
        self._scroll_lines: int = _DEFAULT_SCROLL_LINES
        self._subscribers: list[Callable[[CursorEvent], None]] = []

    @property
    def dpi_scale(self) -> float:
        return max(1.0, float(self._dpi_provider())) if self._auto_dpi else 1.0

    @property
    def auto_dpi(self) -> bool:
        with self._lock:
            return self._auto_dpi

    @auto_dpi.setter
    def auto_dpi(self, enabled: bool) -> None:
        with self._lock:
            self._auto_dpi = bool(enabled)

    @property
    def acceleration(self) -> float:
        with self._lock:
            return self._acceleration

    @acceleration.setter
    def acceleration(self, value: float) -> None:
        with self._lock:
            self._acceleration = max(0.5, min(4.0, float(value)))

    def accelerated_delta(self, delta: float) -> float:
        """Apply DPI auto-scaling and responsive acceleration to relative deltas."""
        scale = self.dpi_scale
        accel = self.acceleration if abs(delta) >= 60 else 1.0
        return float(delta) * scale * accel

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    @property
    def step_px(self) -> int:
        with self._lock:
            return self._step_px

    @step_px.setter
    def step_px(self, value: int) -> None:
        with self._lock:
            self._step_px = max(5, min(1000, int(value)))

    @property
    def scroll_lines(self) -> int:
        with self._lock:
            return self._scroll_lines

    @scroll_lines.setter
    def scroll_lines(self, value: int) -> None:
        with self._lock:
            self._scroll_lines = max(1, min(30, int(value)))

    def set_enabled(self, enabled: bool) -> bool:
        with self._lock:
            self._enabled = bool(enabled)
            x, y = self.position()
            ev = CursorEvent(
                action="toggle",
                x=x,
                y=y,
                label="Cursor ON" if self._enabled else "Cursor OFF",
                ok=True,
                detail="enabled" if self._enabled else "paused",
            )
        self._emit(ev)
        return self._enabled

    def subscribe(self, callback: Callable[[CursorEvent], None]) -> Callable[[], None]:
        """Subscribe to cursor events; returns an unsubscribe callable."""
        with self._lock:
            if callback not in self._subscribers:
                self._subscribers.append(callback)

        def _unsub() -> None:
            with self._lock:
                if callback in self._subscribers:
                    self._subscribers.remove(callback)

        return _unsub

    def _emit(self, event: CursorEvent) -> None:
        with self._lock:
            subs = list(self._subscribers)
        for cb in subs:
            try:
                cb(event)
            except Exception:
                pass

    def _get_backend(self) -> CursorBackend:
        with self._lock:
            if self._backend is not None:
                return self._backend
            if sys.platform == "win32":
                from ..act.windows import WindowsBackend

                self._backend = WindowsBackend()
            else:
                self._backend = _NoOpBackend()
            return self._backend

    def _clamp(self, x: float, y: float) -> tuple[float, float]:
        left, top, width, height = self._bounds_provider()
        right = left + max(1, width) - 1
        bottom = top + max(1, height) - 1
        cx = max(float(left), min(float(right), float(x)))
        cy = max(float(top), min(float(bottom), float(y)))
        return (cx, cy)

    def position(self) -> tuple[float, float]:
        """Return current tracked cursor ``(x, y)``, syncing live OS drift automatically."""
        with self._lock:
            pos = self._cursor_pos_provider()
            if self._x is None or self._y is None:
                if pos is not None:
                    self._x, self._y = self._clamp(pos[0], pos[1])
                    self._last_os_pos = pos
                else:
                    left, top, width, height = self._bounds_provider()
                    self._x = float(left + width * 0.5)
                    self._y = float(top + height * 0.5)
            elif pos is not None and self._last_os_pos is not None:
                if math.hypot(pos[0] - self._last_os_pos[0], pos[1] - self._last_os_pos[1]) > 4.0:
                    # External OS cursor moved rapidly -> sync our anchor immediately
                    self._x, self._y = self._clamp(pos[0], pos[1])
                    self._last_os_pos = pos
            return (self._x, self._y)

    def sync_from_os(self) -> tuple[float, float]:
        """Sync tracked coordinates from the live OS cursor position."""
        with self._lock:
            pos = self._cursor_pos_provider()
            if pos is not None:
                self._x, self._y = self._clamp(pos[0], pos[1])
                self._last_os_pos = pos
            return self.position()

    def _post(self, event: OSEvent) -> None:
        self._get_backend().post(event)

    def move_to(
        self,
        x: float,
        y: float,
        *,
        smooth: bool = False,
        duration_ms: int = 42,
        label: str = "",
    ) -> CursorResult:
        t0 = time.perf_counter()
        with self._lock:
            cur_x, cur_y = self.position()
            tx, ty = self._clamp(x, y)
            try:
                if smooth:
                    dist = math.hypot(tx - cur_x, ty - cur_y)
                    steps = min(10, max(2, int(dist / (55.0 * self.dpi_scale))))
                    if steps > 1 and dist > 2.0:
                        step_ms = max(2, int(duration_ms / steps))
                        for i in range(1, steps):
                            u = i / float(steps)
                            # Smoothstep easing for rapid, zero-lag pointer glide
                            eased = u * u * (3.0 - 2.0 * u)
                            ix = cur_x + (tx - cur_x) * eased
                            iy = cur_y + (ty - cur_y) * eased
                            self._post(OSEvent(kind="mouse_move", x=ix, y=iy))
                            self._post(OSEvent(kind="sleep", ms=step_ms))
                self._post(OSEvent(kind="mouse_move", x=tx, y=ty))
                self._x, self._y = tx, ty
                self._last_os_pos = self._cursor_pos_provider() or (tx, ty)
                tag = label or f"Move ({int(round(tx))}, {int(round(ty))})"
                elapsed = (time.perf_counter() - t0) * 1000.0
                res = CursorResult(
                    matched=True,
                    ok=True,
                    action="move",
                    x=tx,
                    y=ty,
                    summary=f"Cursor moved to ({int(round(tx))}, {int(round(ty))})",
                    detail=f"({int(round(tx))}, {int(round(ty))})",
                    elapsed_ms=elapsed,
                )
                ev = CursorEvent(action="move", x=tx, y=ty, label=tag, ok=True, detail=res.detail)
            except Exception as exc:
                elapsed = (time.perf_counter() - t0) * 1000.0
                res = CursorResult(
                    matched=True,
                    ok=False,
                    action="move",
                    x=cur_x,
                    y=cur_y,
                    summary=f"Cursor move failed: {exc}",
                    detail=str(exc),
                    elapsed_ms=elapsed,
                )
                ev = CursorEvent(action="move", x=cur_x, y=cur_y, label="Move failed", ok=False, detail=str(exc))
        self._emit(ev)
        return res

    def move_by(
        self,
        dx: float,
        dy: float,
        *,
        smooth: bool = False,
        accelerate: bool = False,
        label: str = "",
    ) -> CursorResult:
        with self._lock:
            cx, cy = self.position()
            eff_dx = self.accelerated_delta(dx) if accelerate else float(dx)
            eff_dy = self.accelerated_delta(dy) if accelerate else float(dy)
            return self.move_to(cx + eff_dx, cy + eff_dy, smooth=smooth, label=label)

    def center(self) -> CursorResult:
        left, top, width, height = self._bounds_provider()
        return self.move_to(left + width * 0.5, top + height * 0.5, label="Center")

    def _resolve_target(self, x: float | None, y: float | None) -> tuple[float, float]:
        if x is not None and y is not None:
            tx, ty = self._clamp(x, y)
            self._x, self._y = tx, ty
            return (tx, ty)
        return self.position()

    def click(
        self,
        x: float | None = None,
        y: float | None = None,
        *,
        button: str = "left",
        label: str = "",
    ) -> CursorResult:
        t0 = time.perf_counter()
        action_name = "right_click" if button == "right" else "click"
        action_label = "Right Click" if button == "right" else ("Middle Click" if button == "middle" else "Click")
        with self._lock:
            tx, ty = self._resolve_target(x, y)
            try:
                self._post(OSEvent(kind="mouse_down", x=tx, y=ty, button=button))
                self._post(OSEvent(kind="mouse_up", x=tx, y=ty, button=button))
                elapsed = (time.perf_counter() - t0) * 1000.0
                coord = f"({int(round(tx))}, {int(round(ty))})"
                res = CursorResult(
                    matched=True,
                    ok=True,
                    action=action_name,
                    x=tx,
                    y=ty,
                    summary=f"Cursor {action_label.lower()} at {coord}",
                    detail=coord,
                    elapsed_ms=elapsed,
                )
                ev = CursorEvent(
                    action=action_name,
                    x=tx,
                    y=ty,
                    button=button,
                    label=label or f"{action_label} {coord}",
                    ok=True,
                    detail=coord,
                )
            except Exception as exc:
                elapsed = (time.perf_counter() - t0) * 1000.0
                res = CursorResult(
                    matched=True,
                    ok=False,
                    action=action_name,
                    x=tx,
                    y=ty,
                    summary=f"Cursor {action_label.lower()} failed: {exc}",
                    detail=str(exc),
                    elapsed_ms=elapsed,
                )
                ev = CursorEvent(
                    action=action_name,
                    x=tx,
                    y=ty,
                    button=button,
                    label=f"{action_label} failed",
                    ok=False,
                    detail=str(exc),
                )
        self._emit(ev)
        return res

    def right_click(
        self,
        x: float | None = None,
        y: float | None = None,
        *,
        label: str = "",
    ) -> CursorResult:
        return self.click(x, y, button="right", label=label)

    def double_click(
        self,
        x: float | None = None,
        y: float | None = None,
        *,
        label: str = "",
    ) -> CursorResult:
        t0 = time.perf_counter()
        with self._lock:
            tx, ty = self._resolve_target(x, y)
            try:
                self._post(OSEvent(kind="mouse_down", x=tx, y=ty, button="left", click_state=1))
                self._post(OSEvent(kind="mouse_up", x=tx, y=ty, button="left", click_state=1))
                self._post(OSEvent(kind="sleep", ms=_DOUBLE_CLICK_GAP_MS))
                self._post(OSEvent(kind="mouse_down", x=tx, y=ty, button="left", click_state=2))
                self._post(OSEvent(kind="mouse_up", x=tx, y=ty, button="left", click_state=2))
                elapsed = (time.perf_counter() - t0) * 1000.0
                coord = f"({int(round(tx))}, {int(round(ty))})"
                res = CursorResult(
                    matched=True,
                    ok=True,
                    action="double_click",
                    x=tx,
                    y=ty,
                    summary=f"Cursor double-clicked at {coord}",
                    detail=coord,
                    elapsed_ms=elapsed,
                )
                ev = CursorEvent(
                    action="double_click",
                    x=tx,
                    y=ty,
                    button="left",
                    label=label or f"Double Click {coord}",
                    ok=True,
                    detail=coord,
                )
            except Exception as exc:
                elapsed = (time.perf_counter() - t0) * 1000.0
                res = CursorResult(
                    matched=True,
                    ok=False,
                    action="double_click",
                    x=tx,
                    y=ty,
                    summary=f"Cursor double-click failed: {exc}",
                    detail=str(exc),
                    elapsed_ms=elapsed,
                )
                ev = CursorEvent(
                    action="double_click",
                    x=tx,
                    y=ty,
                    button="left",
                    label="Double Click failed",
                    ok=False,
                    detail=str(exc),
                )
        self._emit(ev)
        return res

    def scroll(
        self,
        dx: int = 0,
        dy: int = 0,
        *,
        x: float | None = None,
        y: float | None = None,
        label: str = "",
    ) -> CursorResult:
        """Scroll wheel at ``(x, y)`` (or tracked cursor).

        Uses OSEvent units matching ``WindowsBackend.post``:
        - ``dy > 0`` scrolls UP, ``dy < 0`` scrolls DOWN
        - ``dx > 0`` scrolls LEFT, ``dx < 0`` scrolls RIGHT
        """
        t0 = time.perf_counter()
        with self._lock:
            tx, ty = self._resolve_target(x, y)
            try:
                self._post(OSEvent(kind="scroll", x=tx, y=ty, dx=int(dx), dy=int(dy)))
                elapsed = (time.perf_counter() - t0) * 1000.0
                dirs: list[str] = []
                if dy > 0:
                    dirs.append(f"up {abs(dy)}")
                elif dy < 0:
                    dirs.append(f"down {abs(dy)}")
                if dx > 0:
                    dirs.append(f"left {abs(dx)}")
                elif dx < 0:
                    dirs.append(f"right {abs(dx)}")
                desc = ", ".join(dirs) or "0"
                coord = f"({int(round(tx))}, {int(round(ty))})"
                res = CursorResult(
                    matched=True,
                    ok=True,
                    action="scroll",
                    x=tx,
                    y=ty,
                    summary=f"Scrolled {desc} at {coord}",
                    detail=f"{desc} @ {coord}",
                    elapsed_ms=elapsed,
                )
                ev = CursorEvent(
                    action="scroll",
                    x=tx,
                    y=ty,
                    dx=int(dx),
                    dy=int(dy),
                    label=label or f"Scroll {desc}",
                    ok=True,
                    detail=res.detail,
                )
            except Exception as exc:
                elapsed = (time.perf_counter() - t0) * 1000.0
                res = CursorResult(
                    matched=True,
                    ok=False,
                    action="scroll",
                    x=tx,
                    y=ty,
                    summary=f"Cursor scroll failed: {exc}",
                    detail=str(exc),
                    elapsed_ms=elapsed,
                )
                ev = CursorEvent(action="scroll", x=tx, y=ty, label="Scroll failed", ok=False, detail=str(exc))
        self._emit(ev)
        return res

    def scroll_direction(
        self,
        direction: str,
        amount: int | None = None,
        *,
        x: float | None = None,
        y: float | None = None,
        label: str = "",
    ) -> CursorResult:
        lines = max(1, min(50, int(amount if amount is not None else self._scroll_lines)))
        d = (direction or "down").strip().casefold()
        dx = 0
        dy = 0
        if d == "up":
            dy = lines
        elif d == "down":
            dy = -lines
        elif d == "left":
            dx = lines
        elif d == "right":
            dx = -lines
        else:
            dy = -lines
        return self.scroll(dx=dx, dy=dy, x=x, y=y, label=label)


# ------------------------------------------------------- Natural Language Parser

_COORD_PAIR = r"(-?\d+(?:\.\d+)?)\s*(?:,|\s+|x)\s*(-?\d+(?:\.\d+)?)"

_MOVE_ABS_RE = re.compile(
    rf"^(?:(?:skyblitz|freefall)\s+)?(?:(?:cursor|mouse|pointer)\s+move|move\s+(?:the\s+)?(?:cursor|mouse|pointer))"
    rf"(?:\s+(?:to|at))?\s+{_COORD_PAIR}(?:\s+(?:smooth|smoothly))?$",
    re.IGNORECASE,
)

_MOVE_DIR_RE = re.compile(
    r"^(?:(?:skyblitz|freefall)\s+)?(?:(?:cursor|mouse|pointer)\s+move|move\s+(?:the\s+)?(?:cursor|mouse|pointer))"
    r"\s+(up|down|left|right)(?:\s+(?:by\s+)?(\d+)(?:\s*(?:px|pixels?))?)?$",
    re.IGNORECASE,
)

_CENTER_RE = re.compile(
    r"^(?:(?:skyblitz|freefall)\s+)?(?:center\s+(?:the\s+)?(?:cursor|mouse|pointer)|(?:cursor|mouse|pointer)\s+center)$",
    re.IGNORECASE,
)

_DOUBLE_CLICK_RE = re.compile(
    rf"^(?:(?:skyblitz|freefall)\s+)?(?:(?:cursor|mouse|pointer)\s+)?(?:double[\s-]*click)(?:\s+(?:at\s+)?{_COORD_PAIR})?$",
    re.IGNORECASE,
)

_RIGHT_CLICK_RE = re.compile(
    rf"^(?:(?:skyblitz|freefall)\s+)?(?:(?:cursor|mouse|pointer)\s+)?(?:right[\s-]*click|context[\s-]*click)(?:\s+(?:at\s+)?{_COORD_PAIR})?$",
    re.IGNORECASE,
)

_LEFT_CLICK_COORD_RE = re.compile(
    rf"^(?:(?:skyblitz|freefall)\s+)?(?:(?:cursor|mouse|pointer)\s+|left[\s-]+)?click(?:\s+at)?\s+{_COORD_PAIR}$",
    re.IGNORECASE,
)

_LEFT_CLICK_BARE_RE = re.compile(
    r"^(?:(?:skyblitz|freefall)\s+)?(?:(?:cursor|mouse|pointer)\s+(?:left[\s-]+)?click|left[\s-]+click)(?:\s+(?:here|now))?$",
    re.IGNORECASE,
)

_SCROLL_RE = re.compile(
    rf"^(?:(?:skyblitz|freefall)\s+)?(?:(?:cursor|mouse|pointer)\s+)?scroll\s+"
    rf"(up|down|left|right)(?:\s+(?:by\s+)?(\d+)(?:\s*(?:lines?|clicks?|steps?|ticks?))?)?"
    rf"(?:\s+(?:at\s+)?{_COORD_PAIR})?$",
    re.IGNORECASE,
)


def parse_cursor_command(text: str) -> dict[str, Any] | None:
    """Parse an explicit cursor command into an action dict, or return ``None``."""
    if not isinstance(text, str):
        return None
    norm = " ".join(text.strip().rstrip(".!").split())
    if not norm or len(norm) > 160:
        return None

    m = _CENTER_RE.match(norm)
    if m:
        return {"kind": "cursor", "op": "center", "summary": "Centered cursor"}

    m = _MOVE_ABS_RE.match(norm)
    if m:
        x = float(m.group(1))
        y = float(m.group(2))
        smooth = norm.lower().endswith(("smooth", "smoothly"))
        return {
            "kind": "cursor",
            "op": "move_to",
            "x": x,
            "y": y,
            "smooth": smooth,
            "summary": f"Moved cursor to ({int(round(x))}, {int(round(y))})",
        }

    m = _MOVE_DIR_RE.match(norm)
    if m:
        direction = m.group(1).lower()
        px = int(m.group(2)) if m.group(2) else _DEFAULT_MOVE_STEP_PX
        dx, dy = {
            "left": (-px, 0),
            "right": (px, 0),
            "up": (0, -px),
            "down": (0, px),
        }[direction]
        return {
            "kind": "cursor",
            "op": "move_by",
            "dx": dx,
            "dy": dy,
            "summary": f"Moved cursor {direction} {px}px",
        }

    m = _DOUBLE_CLICK_RE.match(norm)
    if m:
        x = float(m.group(1)) if m.group(1) else None
        y = float(m.group(2)) if m.group(2) else None
        at = f" at ({int(round(x))}, {int(round(y))})" if x is not None and y is not None else ""
        return {
            "kind": "cursor",
            "op": "double_click",
            "x": x,
            "y": y,
            "summary": f"Double-clicked{at}",
        }

    m = _RIGHT_CLICK_RE.match(norm)
    if m:
        x = float(m.group(1)) if m.group(1) else None
        y = float(m.group(2)) if m.group(2) else None
        at = f" at ({int(round(x))}, {int(round(y))})" if x is not None and y is not None else ""
        return {
            "kind": "cursor",
            "op": "right_click",
            "x": x,
            "y": y,
            "summary": f"Right-clicked{at}",
        }

    m = _LEFT_CLICK_COORD_RE.match(norm)
    if m:
        x = float(m.group(1))
        y = float(m.group(2))
        return {
            "kind": "cursor",
            "op": "click",
            "x": x,
            "y": y,
            "summary": f"Clicked at ({int(round(x))}, {int(round(y))})",
        }

    m = _LEFT_CLICK_BARE_RE.match(norm)
    if m:
        return {
            "kind": "cursor",
            "op": "click",
            "x": None,
            "y": None,
            "summary": "Left-clicked at cursor",
        }

    m = _SCROLL_RE.match(norm)
    if m:
        direction = m.group(1).lower()
        amount = int(m.group(2)) if m.group(2) else None
        x = float(m.group(3)) if m.group(3) else None
        y = float(m.group(4)) if m.group(4) else None
        amt_txt = f" {amount}" if amount is not None else ""
        return {
            "kind": "cursor",
            "op": "scroll",
            "direction": direction,
            "amount": amount,
            "x": x,
            "y": y,
            "summary": f"Scrolled {direction}{amt_txt}",
        }

    return None


def execute_cursor_action(action: dict[str, Any], cursor: SkyBlitzCursor | None = None) -> CursorResult:
    """Execute a parsed cursor action dict using ``cursor`` (default singleton)."""
    ctrl = cursor or get_cursor()
    op = str(action.get("op") or "")
    if op == "center":
        return ctrl.center()
    if op == "move_to":
        return ctrl.move_to(float(action["x"]), float(action["y"]), smooth=bool(action.get("smooth", False)))
    if op == "move_by":
        return ctrl.move_by(float(action["dx"]), float(action["dy"]))
    if op == "click":
        return ctrl.click(action.get("x"), action.get("y"))
    if op == "right_click":
        return ctrl.right_click(action.get("x"), action.get("y"))
    if op == "double_click":
        return ctrl.double_click(action.get("x"), action.get("y"))
    if op == "scroll":
        return ctrl.scroll_direction(
            str(action.get("direction") or "down"),
            action.get("amount"),
            x=action.get("x"),
            y=action.get("y"),
        )
    cx, cy = ctrl.position()
    return CursorResult(
        matched=False,
        ok=False,
        action=op or "unknown",
        x=cx,
        y=cy,
        summary=f"Unsupported cursor op: {op}",
        detail=op,
    )


def execute_cursor_command(text: str, cursor: SkyBlitzCursor | None = None) -> CursorResult:
    """Parse and execute a text cursor command immediately."""
    action = parse_cursor_command(text)
    if action is None:
        ctrl = cursor or get_cursor()
        cx, cy = ctrl.position()
        return CursorResult(
            matched=False,
            ok=False,
            action="none",
            x=cx,
            y=cy,
            summary="",
            detail="",
        )
    return execute_cursor_action(action, cursor=cursor)


_SINGLETON_LOCK = threading.Lock()
_SINGLETON: SkyBlitzCursor | None = None


def get_cursor() -> SkyBlitzCursor:
    """Return the process-wide ``SkyBlitzCursor`` singleton."""
    global _SINGLETON
    with _SINGLETON_LOCK:
        if _SINGLETON is None:
            _SINGLETON = SkyBlitzCursor()
        return _SINGLETON


__all__ = [
    "CursorBackend",
    "CursorEvent",
    "CursorResult",
    "SkyBlitzCursor",
    "execute_cursor_action",
    "execute_cursor_command",
    "get_cursor",
    "parse_cursor_command",
]
