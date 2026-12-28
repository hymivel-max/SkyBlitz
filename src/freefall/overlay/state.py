"""Thread-safe state model for the Freefall Windows overlay."""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

# Freefall palette tokens
COLOR_CANOPY = "#FF6233"
COLOR_SKY = "#5E9BFF"
COLOR_HOLD = "#F2A600"
COLOR_CUTAWAY = "#E3365A"
COLOR_LANDED = "#1FA971"

# Dark HUD surface tokens
COLOR_BG_PILL = "#14161A"
COLOR_BG_SURFACE = "#1D2027"
COLOR_BORDER = "#2F3542"
COLOR_TEXT = "#F4F6FA"
COLOR_TEXT_MUTED = "#9AA4B2"
COLOR_BUTTON_BG = "#262B35"
COLOR_BUTTON_HOVER = "#323846"

NAMED_COLORS: dict[str, str] = {
    "canopy": COLOR_CANOPY,
    "sky": COLOR_SKY,
    "hold": COLOR_HOLD,
    "cutaway": COLOR_CUTAWAY,
    "landed": COLOR_LANDED,
    "red": COLOR_CUTAWAY,
    "orange": COLOR_CANOPY,
    "yellow": COLOR_HOLD,
    "green": COLOR_LANDED,
    "mint": "#34D399",
    "teal": "#2DD4BF",
    "cyan": "#22D3EE",
    "blue": COLOR_SKY,
    "indigo": "#818CF8",
    "purple": "#C084FC",
    "pink": "#F472B6",
    "brown": "#B47A53",
    "gray": "#9AA4B2",
    "grey": "#9AA4B2",
    "white": "#F4F6FA",
    "black": "#14161A",
}


class BuddyState(str, Enum):
    """High-level status displayed by the floating pill and Drop indicator."""

    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    WORKING = "working"
    WAITING = "waiting"
    PAUSED = "paused"
    ERROR = "error"
    DONE = "done"


STATE_COLORS: dict[BuddyState, str] = {
    BuddyState.IDLE: COLOR_TEXT_MUTED,
    BuddyState.LISTENING: COLOR_SKY,
    BuddyState.THINKING: COLOR_SKY,
    BuddyState.WORKING: COLOR_CANOPY,
    BuddyState.WAITING: COLOR_HOLD,
    BuddyState.PAUSED: COLOR_HOLD,
    BuddyState.ERROR: COLOR_CUTAWAY,
    BuddyState.DONE: COLOR_LANDED,
}

STATE_LABELS: dict[BuddyState, str] = {
    BuddyState.IDLE: "Ready",
    BuddyState.LISTENING: "Listening",
    BuddyState.THINKING: "Thinking",
    BuddyState.WORKING: "Working",
    BuddyState.WAITING: "Waiting",
    BuddyState.PAUSED: "Paused",
    BuddyState.ERROR: "Error",
    BuddyState.DONE: "Done",
}


def resolve_color(color: str | None, default: str = COLOR_CANOPY) -> str:
    """Normalize a named or ``#RRGGBB[AA]`` color string to Tk ``#RRGGBB``."""
    if not color:
        return default
    raw = color.strip().lower()
    if raw in NAMED_COLORS:
        return NAMED_COLORS[raw]
    if raw.startswith("#"):
        hex_part = raw[1:]
        if len(hex_part) == 6 and all(ch in "0123456789abcdef" for ch in hex_part):
            return f"#{hex_part.upper()}"
        if len(hex_part) == 8 and all(ch in "0123456789abcdef" for ch in hex_part):
            return f"#{hex_part[:6].upper()}"
    return default


def _coerce_buddy_state(value: BuddyState | str) -> BuddyState:
    if isinstance(value, BuddyState):
        return value
    try:
        return BuddyState(str(value).strip().lower())
    except ValueError:
        return BuddyState.IDLE


@dataclass(slots=True)
class DrawItem:
    """A single HUD drawing item rendered on the click-through overlay canvas."""

    kind: str  # box | highlight | circle | arrow | label | text | step | line
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    r: float = 0.0
    x1: float = 0.0
    y1: float = 0.0
    x2: float = 0.0
    y2: float = 0.0
    step: int = 0
    label: str = ""
    text: str = ""
    color: str = COLOR_CANOPY
    width: float = 2.5
    ttl: float = 6.0
    item_id: str | None = None
    created_at: float = field(default_factory=time.monotonic)

    def __post_init__(self) -> None:
        self.kind = self.kind.strip().lower()
        if self.kind == "rect":
            self.kind = "box"
        self.color = resolve_color(self.color, COLOR_CANOPY)

    def is_expired(self, now: float) -> bool:
        if self.ttl <= 0 or math.isinf(self.ttl):
            return False
        return (now - self.created_at) >= self.ttl

    def remaining_ratio(self, now: float) -> float:
        """Return 1.0 while fully visible, ramping to 0.0 during the last 0.6s."""
        if self.ttl <= 0 or math.isinf(self.ttl):
            return 1.0
        rem = self.ttl - (now - self.created_at)
        if rem <= 0.0:
            return 0.0
        fade = min(0.6, self.ttl * 0.25)
        if fade <= 0.0 or rem >= fade:
            return 1.0
        return rem / fade


@dataclass(slots=True)
class Ripple:
    """Expanding click feedback ring at a physical screen coordinate."""

    x: float
    y: float
    color: str = COLOR_CANOPY
    duration: float = 0.55
    max_radius: float = 44.0
    created_at: float = field(default_factory=time.monotonic)

    def progress(self, now: float) -> float:
        if self.duration <= 0:
            return 1.0
        return min(1.0, max(0.0, (now - self.created_at) / self.duration))

    def is_expired(self, now: float) -> bool:
        return (now - self.created_at) >= self.duration


@dataclass(slots=True)
class TargetIndicator:
    """Floating Drop cursor target position."""

    x: float
    y: float
    label: str = ""
    updated_at: float = field(default_factory=time.monotonic)


@dataclass(slots=True)
class CaptionState:
    """Transient transcript or agent reply banner."""

    text: str
    kind: str = "say"  # say | hear | info | error
    ttl: float = 5.0
    created_at: float = field(default_factory=time.monotonic)

    def is_expired(self, now: float) -> bool:
        if self.ttl <= 0 or math.isinf(self.ttl):
            return False
        return (now - self.created_at) >= self.ttl


@dataclass(slots=True)
class ConfirmState:
    """Pending risky-action confirmation with anti-self-approval settle."""

    confirm_id: str
    summary: str
    deadline: float
    created_at: float = field(default_factory=time.monotonic)
    approved_at: float | None = None
    on_confirm: Callable[[], Any] | None = None
    on_cancel: Callable[[], Any] | None = None
    settle_seconds: float = 1.0

    def is_settled(self, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        return (ts - self.created_at) >= self.settle_seconds

    def settle_remaining(self, now: float | None = None) -> float:
        ts = time.monotonic() if now is None else now
        return max(0.0, self.settle_seconds - (ts - self.created_at))

    def seconds_remaining(self, now: float | None = None) -> float:
        ts = time.monotonic() if now is None else now
        return max(0.0, self.deadline - ts)

    def is_expired(self, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        return ts >= self.deadline


@dataclass(slots=True)
class OverlaySnapshot:
    """Immutable-style snapshot copied once per UI tick under the state lock."""

    status: BuddyState
    status_label: str
    status_since: float
    target: TargetIndicator | None
    ripples: tuple[Ripple, ...]
    draws: tuple[DrawItem, ...]
    caption: CaptionState | None
    confirm: ConfirmState | None
    visible: bool
    capture_excluded: bool
    mic_active: bool
    version: int


class OverlayState:
    """Lock-guarded shared state read by the Tk overlay and written by workers."""

    def __init__(
        self,
        *,
        visible: bool = True,
        capture_excluded: bool = True,
    ) -> None:
        self._lock = threading.RLock()
        self._status: BuddyState = BuddyState.IDLE
        self._status_label: str = ""
        self._status_since: float = time.monotonic()
        self._target: TargetIndicator | None = None
        self._ripples: list[Ripple] = []
        self._draws: list[DrawItem] = []
        self._caption: CaptionState | None = None
        self._confirm: ConfirmState | None = None
        self._visible: bool = bool(visible)
        self._capture_excluded: bool = bool(capture_excluded)
        self._mic_active: bool = False
        self._stop_callback: Callable[[], Any] | None = None
        self._version: int = 0

    def _bump(self) -> None:
        self._version += 1

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    @property
    def visible(self) -> bool:
        with self._lock:
            return self._visible

    @property
    def capture_excluded(self) -> bool:
        with self._lock:
            return self._capture_excluded

    def set_status(self, state: BuddyState | str, label: str = "") -> None:
        coerced = _coerce_buddy_state(state)
        now = time.monotonic()
        with self._lock:
            if coerced != self._status:
                self._status = coerced
                self._status_since = now
            self._status_label = str(label or "")
            self._bump()

    def set_target(self, x: float, y: float, label: str = "") -> None:
        now = time.monotonic()
        with self._lock:
            self._target = TargetIndicator(
                x=float(x),
                y=float(y),
                label=str(label or ""),
                updated_at=now,
            )
            self._bump()

    def clear_target(self) -> None:
        with self._lock:
            if self._target is not None:
                self._target = None
                self._bump()

    def add_ripple(
        self,
        x: float,
        y: float,
        color: str | None = None,
        duration: float = 0.55,
        max_radius: float = 44.0,
    ) -> None:
        ripple = Ripple(
            x=float(x),
            y=float(y),
            color=resolve_color(color, COLOR_CANOPY),
            duration=max(0.08, float(duration)),
            max_radius=max(12.0, float(max_radius)),
            created_at=time.monotonic(),
        )
        with self._lock:
            # Cap live ripples to keep canvas updates instant under rapid clicks
            if len(self._ripples) >= 16:
                self._ripples = self._ripples[-15:]
            self._ripples.append(ripple)
            self._bump()

    def add_draw(self, item: DrawItem) -> None:
        with self._lock:
            if item.item_id:
                self._draws = [d for d in self._draws if d.item_id != item.item_id]
            elif len(self._draws) >= 64:
                self._draws = self._draws[-63:]
            self._draws.append(item)
            self._bump()

    def erase_draw(self, item_id: str) -> bool:
        with self._lock:
            before = len(self._draws)
            self._draws = [d for d in self._draws if d.item_id != item_id]
            removed = len(self._draws) != before
            if removed:
                self._bump()
            return removed

    def clear_draws(self) -> None:
        with self._lock:
            if self._draws:
                self._draws.clear()
                self._bump()

    def set_caption(self, text: str, kind: str = "say", ttl: float = 5.0) -> None:
        cleaned = str(text or "").strip()
        with self._lock:
            if not cleaned:
                if self._caption is not None:
                    self._caption = None
                    self._bump()
                return
            self._caption = CaptionState(
                text=cleaned,
                kind=str(kind or "say").strip().lower(),
                ttl=float(ttl),
                created_at=time.monotonic(),
            )
            self._bump()

    def clear_caption(self) -> None:
        with self._lock:
            if self._caption is not None:
                self._caption = None
                self._bump()

    def show_confirm(
        self,
        confirm_id: str,
        summary: str,
        timeout: float = 15.0,
        *,
        on_confirm: Callable[[], Any] | None = None,
        on_cancel: Callable[[], Any] | None = None,
        settle_seconds: float = 1.0,
        deadline: float | None = None,
    ) -> ConfirmState:
        now = time.monotonic()
        end = (now + max(1.0, float(timeout))) if deadline is None else float(deadline)
        confirm = ConfirmState(
            confirm_id=str(confirm_id),
            summary=str(summary or "").strip(),
            deadline=end,
            created_at=now,
            approved_at=None,
            on_confirm=on_confirm,
            on_cancel=on_cancel,
            settle_seconds=max(0.0, float(settle_seconds)),
        )
        with self._lock:
            self._confirm = confirm
            self._bump()
        return confirm

    def approve_confirm(self, confirm_id: str | None = None) -> bool:
        """Approve active confirmation if the anti-self-approval settle has elapsed."""
        now = time.monotonic()
        callback: Callable[[], Any] | None = None
        with self._lock:
            confirm = self._confirm
            if confirm is None:
                return False
            if confirm_id is not None and confirm.confirm_id != confirm_id:
                return False
            if not confirm.is_settled(now) or confirm.approved_at is not None:
                return False
            confirm.approved_at = now
            callback = confirm.on_confirm
            self._confirm = None
            self._bump()
        if callback is not None:
            callback()
        return True

    def cancel_confirm(self, confirm_id: str | None = None) -> bool:
        """Cancel active confirmation and invoke its callback outside the lock."""
        callback: Callable[[], Any] | None = None
        with self._lock:
            confirm = self._confirm
            if confirm is None:
                return False
            if confirm_id is not None and confirm.confirm_id != confirm_id:
                return False
            callback = confirm.on_cancel
            self._confirm = None
            self._bump()
        if callback is not None:
            callback()
        return True

    def clear_confirm(self, confirm_id: str | None = None) -> None:
        with self._lock:
            if self._confirm is None:
                return
            if confirm_id is not None and self._confirm.confirm_id != confirm_id:
                return
            self._confirm = None
            self._bump()

    def set_visible(self, visible: bool) -> None:
        flag = bool(visible)
        with self._lock:
            if self._visible != flag:
                self._visible = flag
                self._bump()

    def set_capture_excluded(self, excluded: bool) -> None:
        flag = bool(excluded)
        with self._lock:
            if self._capture_excluded != flag:
                self._capture_excluded = flag
                self._bump()

    def set_mic_active(self, active: bool) -> None:
        flag = bool(active)
        with self._lock:
            if self._mic_active != flag:
                self._mic_active = flag
                self._bump()

    def set_stop_callback(self, callback: Callable[[], Any] | None) -> None:
        with self._lock:
            self._stop_callback = callback

    def trigger_stop(self) -> None:
        with self._lock:
            cb = self._stop_callback
        if cb is not None:
            cb()

    def snapshot(self, now: float | None = None) -> OverlaySnapshot:
        """Prune expired transient items and return a consistent snapshot."""
        ts = time.monotonic() if now is None else now
        expired_cancel: Callable[[], Any] | None = None
        with self._lock:
            changed = False
            if self._ripples:
                kept_ripples = [r for r in self._ripples if not r.is_expired(ts)]
                if len(kept_ripples) != len(self._ripples):
                    self._ripples = kept_ripples
                    changed = True
            if self._draws:
                kept_draws = [d for d in self._draws if not d.is_expired(ts)]
                if len(kept_draws) != len(self._draws):
                    self._draws = kept_draws
                    changed = True
            if self._caption is not None and self._caption.is_expired(ts):
                self._caption = None
                changed = True
            if self._confirm is not None and self._confirm.is_expired(ts):
                expired_cancel = self._confirm.on_cancel
                self._confirm = None
                changed = True
            if changed:
                self._bump()
            snap = OverlaySnapshot(
                status=self._status,
                status_label=self._status_label,
                status_since=self._status_since,
                target=self._target,
                ripples=tuple(self._ripples),
                draws=tuple(self._draws),
                caption=self._caption,
                confirm=self._confirm,
                visible=self._visible,
                capture_excluded=self._capture_excluded,
                mic_active=self._mic_active,
                version=self._version,
            )
        if expired_cancel is not None:
            expired_cancel()
        return snap


__all__ = [
    "BuddyState",
    "COLOR_BG_PILL",
    "COLOR_BG_SURFACE",
    "COLOR_BORDER",
    "COLOR_BUTTON_BG",
    "COLOR_BUTTON_HOVER",
    "COLOR_CANOPY",
    "COLOR_CUTAWAY",
    "COLOR_HOLD",
    "COLOR_LANDED",
    "COLOR_SKY",
    "COLOR_TEXT",
    "COLOR_TEXT_MUTED",
    "CaptionState",
    "ConfirmState",
    "DrawItem",
    "NAMED_COLORS",
    "OverlaySnapshot",
    "OverlayState",
    "Ripple",
    "STATE_COLORS",
    "STATE_LABELS",
    "TargetIndicator",
    "resolve_color",
]
