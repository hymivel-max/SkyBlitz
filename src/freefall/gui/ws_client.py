"""Background asyncio WebSocket client for SkyBlitz's ``/v1/session`` protocol.

Handles:
- JSON Envelope framing matching ``protocol/freefall-protocol.v1.json``
- Binary ``MediaFrame`` packing/unpacking (``>BdI`` 13-byte header)
- HMAC-SHA256 ``owner_nonce`` / ``owner_proof`` mutual authentication
- Thread-safe event queue polled by the Tk UI thread
- Exponential-backoff auto-reconnect
- Optional graceful local screen capture (``mss`` + ``PIL``) and mic (``sounddevice``)
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import importlib.util
import io
import json
import queue
import secrets
import struct
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from ..redact import redact
from .voice_out import OptionalSpeakerPlayer

# Protocol constants (freefall-protocol.v1.json)
MEDIA_HEADER = struct.Struct(">BdI")  # kind:uint8, ts:float64, seq:uint32
MEDIA_SCREEN_FRAME = 1  # JPEG, client -> brain
MEDIA_AUDIO_IN = 2      # PCM16 24 kHz mono, client -> brain
MEDIA_VOICE_OUT = 3     # PCM16 24 kHz mono, brain -> client

OWNER_APP_ROLE = b"freefall owner app\n"
OWNER_BRAIN_ROLE = b"freefall owner brain\n"


def compute_owner_proof(token: str, role: bytes, nonce: str) -> str:
    return hmac.new(token.encode("utf-8"), role + nonce.encode("utf-8"), hashlib.sha256).hexdigest()


def pack_media_frame(kind: int, payload: bytes, seq: int, ts: float | None = None) -> bytes:
    """Pack a SkyBlitz binary MediaFrame with the 13-byte ``>BdI`` header."""
    stamp = time.monotonic() if ts is None else float(ts)
    return MEDIA_HEADER.pack(kind & 0xFF, stamp, seq & 0xFFFFFFFF) + payload


def unpack_media_frame(data: bytes) -> tuple[int, float, int, bytes] | None:
    """Unpack a SkyBlitz binary MediaFrame, returning ``(kind, ts, seq, payload)``."""
    if len(data) < MEDIA_HEADER.size:
        return None
    kind, ts, seq = MEDIA_HEADER.unpack_from(data, 0)
    return kind, ts, seq, data[MEDIA_HEADER.size :]


@dataclass(frozen=True)
class GuiEvent:
    """Thread-safe event delivered from the WS worker thread to the Tk UI thread."""

    kind: str
    payload: dict[str, Any]


# --------------------------------------------------------------- Dependency probes

def probe_dependencies() -> dict[str, tuple[bool, str]]:
    """Check optional runtime dependencies without crashing when missing."""
    checks = (
        ("websockets", "websockets", "Brain WebSocket connection"),
        ("httpx", "httpx", "Model HTTP client"),
        ("numpy", "numpy", "Audio/frame processing"),
        ("mss", "mss", "Screen capture (Drive/Background)"),
        ("PIL", "PIL", "Frame JPEG encoding"),
        ("pywin32", "win32api", "Windows shell/AX extras"),
        ("sounddevice", "sounddevice", "Local microphone / Live voice"),
    )
    out: dict[str, tuple[bool, str]] = {}
    for label, mod_name, purpose in checks:
        ok = False
        try:
            spec = importlib.util.find_spec(mod_name)
            ok = spec is not None
        except Exception:
            ok = False
        if not ok:
            try:
                importlib.import_module(mod_name)
                ok = True
            except Exception:
                ok = False
        if ok:
            out[label] = (True, f"installed — {purpose}")
        else:
            out[label] = (False, f"missing — {purpose}")
    return out


def _primary_display_info() -> dict[str, Any]:
    """Return a valid protocol Display dict without requiring pywin32/mss."""
    width, height, scale = 1920, 1080, 1.0
    if sys.platform == "win32":
        try:
            import ctypes

            user32 = ctypes.windll.user32
            w = int(user32.GetSystemMetrics(0))
            h = int(user32.GetSystemMetrics(1))
            if w > 0 and h > 0:
                width, height = w, h
            try:
                dpi = int(user32.GetDpiForSystem())
                if dpi > 0:
                    scale = round(dpi / 96.0, 2)
            except Exception:
                pass
        except Exception:
            pass
    return {"id": 1, "width_pt": width, "height_pt": height, "scale": scale, "origin": [0, 0]}


# --------------------------------------------------------------- Optional captures

class OptionalScreenCapture:
    """Graceful screen capture loop using ``mss`` + ``PIL`` when installed."""

    def __init__(self, on_frame: Callable[[bytes, int, int], None], fps: float = 1.0) -> None:
        self._on_frame = on_frame
        self._fps = max(0.2, min(4.0, float(fps)))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @staticmethod
    def is_available() -> tuple[bool, str]:
        if importlib.util.find_spec("mss") is None:
            return False, "mss not installed (pip install mss pillow)"
        if importlib.util.find_spec("PIL") is None:
            return False, "Pillow not installed (pip install mss pillow)"
        return True, "ready"

    def start(self) -> tuple[bool, str]:
        ok, msg = self.is_available()
        if not ok:
            return False, msg
        if self._thread and self._thread.is_alive():
            return True, "running"
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="freefall-gui-capture", daemon=True)
        self._thread.start()
        return True, "running"

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def _loop(self) -> None:
        try:
            import mss
            from PIL import Image
        except Exception:
            return
        interval = 1.0 / self._fps
        try:
            with mss.mss() as sct:
                monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                while not self._stop.is_set():
                    t0 = time.monotonic()
                    shot = sct.grab(monitor)
                    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                    max_edge = 1280
                    w, h = img.size
                    if max(w, h) > max_edge:
                        ratio = max_edge / float(max(w, h))
                        img = img.resize((max(1, int(w * ratio)), max(1, int(h * ratio))), Image.BILINEAR)
                        w, h = img.size
                    buf = io.BytesIO()
                    img.save(buf, format="JPEG", quality=72, optimize=False)
                    self._on_frame(buf.getvalue(), w, h)
                    elapsed = time.monotonic() - t0
                    self._stop.wait(max(0.05, interval - elapsed))
        except Exception:
            pass


class OptionalMicCapture:
    """Graceful microphone capture using ``sounddevice`` when installed."""

    SAMPLE_RATE = 24000

    def __init__(
        self,
        on_chunk: Callable[[bytes], None],
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self._on_chunk = on_chunk
        self._on_error = on_error
        self._stream: Any = None
        self._running = False

    @staticmethod
    def is_available() -> tuple[bool, str]:
        if importlib.util.find_spec("sounddevice") is None:
            return False, "sounddevice not installed (pip install 'skyblitz[voice]')"
        return True, "ready"

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> tuple[bool, str]:
        if self._running:
            return True, "listening"
        ok, msg = self.is_available()
        if not ok:
            return False, msg
        try:
            import sounddevice as sd

            def _cb(indata: Any, frames: int, time_info: Any, status: Any) -> None:
                del frames, time_info, status
                if self._running:
                    self._on_chunk(bytes(indata))

            self._running = True
            self._stream = sd.RawInputStream(
                samplerate=self.SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=480,  # 20 ms low-latency chunks (was 100 ms)
                callback=_cb,
            )
            self._stream.start()
            return True, "listening"
        except Exception as exc:
            self._running = False
            self._stream = None
            err = f"Microphone unavailable: {redact(str(exc))}"
            if self._on_error:
                self._on_error(err)
            return False, err

    def stop(self) -> None:
        self._running = False
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass


# --------------------------------------------------------------- WS client

class FreefallWSClient:
    """Dedicated background-thread asyncio WebSocket client for SkyBlitz."""

    def __init__(
        self,
        url: str,
        event_queue: "queue.Queue[GuiEvent]",
        *,
        owner_token: str | None = None,
        mode: str = "dry-run",
        confirm_risky: bool = True,
        speak_replies: bool = True,
        client_name: str = "SkyBlitzWindowsGUI/0.1",
    ) -> None:
        self._url = url
        self._events = event_queue
        self._owner_token = owner_token
        self._mode = mode
        self._confirm_risky = confirm_risky
        self._speak_replies = bool(speak_replies)
        self._client_name = client_name
        self.speaker = OptionalSpeakerPlayer()
        self.speaker.set_enabled(self._speak_replies)

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._ws: Any = None
        self._connected = False
        self._session_id: str | None = None
        self._active_task_id: int | str | None = None
        self._frame_seq = 0
        self._audio_seq = 0
        self._last_frame_size: tuple[int, int] | None = None
        self._clock_t0 = time.monotonic()
        self._pending_sends: list[tuple[str, Any]] = []
        self._lock = threading.Lock()
        self._send_queue: asyncio.Queue[str | bytes] | None = None
        self._abort_exec = threading.Event()
        self._win_backend: Any = None
        self._held_state: Any = None
        self._exec_lock = threading.Lock()
        self._own_hwnds_fn: Callable[[], tuple[int, ...]] | None = None
        self._target_hwnd_fn: Callable[[], int | None] | None = None

    def set_window_context(
        self,
        *,
        own_hwnds_fn: Callable[[], tuple[int, ...]] | None = None,
        target_hwnd_fn: Callable[[], int | None] | None = None,
    ) -> None:
        """Supply SkyBlitz GUI HWND(s) and last external target HWND for focus verification."""
        self._own_hwnds_fn = own_hwnds_fn
        self._target_hwnd_fn = target_hwnd_fn

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def session_id(self) -> str | None:
        return self._session_id

    @property
    def mode(self) -> str:
        return self._mode

    def update_config(
        self,
        *,
        url: str | None = None,
        owner_token: str | None = None,
        mode: str | None = None,
        confirm_risky: bool | None = None,
        speak_replies: bool | None = None,
    ) -> None:
        with self._lock:
            if url is not None:
                self._url = url
            if owner_token is not None:
                self._owner_token = owner_token
            if mode is not None:
                self._mode = mode
            if confirm_risky is not None:
                self._confirm_risky = confirm_risky
            if speak_replies is not None:
                self._speak_replies = bool(speak_replies)
                self.speaker.set_enabled(self._speak_replies)

    def _emit(self, _event_kind: str, /, **payload: Any) -> None:
        self._events.put(GuiEvent(kind=_event_kind, payload=payload))

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_thread, name="freefall-ws-client", daemon=True)
        self._thread.start()

    def close(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        loop = self._loop
        ws = self._ws
        if loop and loop.is_running():
            async def _shutdown() -> None:
                if ws is not None:
                    try:
                        await ws.close()
                    except Exception:
                        pass

            try:
                asyncio.run_coroutine_threadsafe(_shutdown(), loop)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        self._thread = None
        self._connected = False
        self.speaker.close()

    def _enqueue(self, item: str | bytes) -> bool:
        loop = self._loop
        sq = self._send_queue
        if loop is None or not loop.is_running() or sq is None or not self._connected:
            return False
        try:
            loop.call_soon_threadsafe(sq.put_nowait, item)
            return True
        except Exception:
            return False

    def _send_envelope(self, event_type: str, data: dict[str, Any]) -> bool:
        envelope = {"type": event_type, "data": data}
        return self._enqueue(json.dumps(envelope, ensure_ascii=False))

    # ----------------------------------------------------------- Public commands

    def send_task(self, text: str, mode: str | None = None) -> bool:
        clean = (text or "").strip()
        if not clean:
            return False
        self._abort_exec.clear()
        if mode and mode != self._mode:
            self._mode = mode
        if self._mode == "drive":
            # Signal drive consent before task starts.
            self._send_envelope(
                "client.state",
                {
                    "held": [],
                    "frontmost_app": None,
                    "pointer": {"x": 0, "y": 0},
                    "drive_consent": True,
                },
            )
        return self._send_envelope("input.text.append", {"text": clean})

    def send_confirm(self, confirm_id: str, approved: bool) -> bool:
        return self._send_envelope("confirm.reply", {"confirm_id": str(confirm_id), "approved": bool(approved)})

    def send_drive_reply(self, request_id: str, approved: bool) -> bool:
        if approved:
            self._send_envelope(
                "client.state",
                {
                    "held": [],
                    "frontmost_app": None,
                    "pointer": {"x": 0, "y": 0},
                    "drive_consent": True,
                },
            )
        return self._send_envelope("drive.reply", {"request_id": str(request_id), "approved": bool(approved)})

    def send_stop(self) -> bool:
        self._abort_exec.set()
        ok = False
        if self._active_task_id is not None:
            ok = self._send_envelope("task.finish", {"task_id": self._active_task_id})
        nack_ok = self._send_envelope(
            "computer.input.nack",
            {"scope": "escape", "cmd_ids": [], "released": []},
        )
        return ok or nack_ok

    def send_mode(self, mode: str) -> bool:
        if mode not in ("dry-run", "background", "drive", "guide"):
            return False
        self._mode = mode
        return self._send_envelope("session.mode", {"mode": mode, "drive_consent": mode == "drive"})

    def set_live(self, enabled: bool, provider: str | None = None, speak: bool | None = None) -> bool:
        if enabled:
            self._abort_exec.clear()
            want_speak = self._speak_replies if speak is None else bool(speak)
            payload: dict[str, Any] = {"speak": want_speak}
            if provider:
                payload["provider"] = provider
            return self._send_envelope("live.start", payload)
        self.speaker.flush()
        return self._send_envelope("live.stop", {})

    def send_frame(self, jpeg_bytes: bytes, width: int, height: int) -> bool:
        if not self._connected or not jpeg_bytes:
            return False
        self._frame_seq += 1
        seq = self._frame_seq
        self._last_frame_size = (max(1, int(width)), max(1, int(height)))
        ts = time.monotonic() - self._clock_t0
        # Send binary frame BEFORE media.frame.meta so server ring already holds f.seq
        frame = pack_media_frame(MEDIA_SCREEN_FRAME, jpeg_bytes, seq, ts)
        bin_ok = self._enqueue(frame)
        meta_ok = self._send_envelope(
            "media.frame.meta",
            {"seq": seq, "width": int(width), "height": int(height), "display": 1, "scale": 1, "captured": ts},
        )
        return bin_ok and meta_ok

    def send_audio_chunk(self, pcm_bytes: bytes) -> bool:
        if not self._connected or not pcm_bytes:
            return False
        self._audio_seq += 1
        ts = time.monotonic() - self._clock_t0
        return self._enqueue(pack_media_frame(MEDIA_AUDIO_IN, pcm_bytes, self._audio_seq, ts))

    def send_audio_end(self) -> bool:
        return self._send_envelope("input.audio.end", {})

    # ----------------------------------------------------------- Async worker

    def _run_thread(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._main_loop())
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:
                pass
            loop.close()
            self._loop = None

    async def _main_loop(self) -> None:
        try:
            from websockets.asyncio.client import connect as ws_connect
        except ImportError:
            self._emit("ws.error", message="websockets package is not installed.")
            return

        backoff = 0.5
        while not self._stop_event.is_set():
            with self._lock:
                url = self._url
                owner_token = self._owner_token
                mode = self._mode
                confirm_risky = self._confirm_risky

            self._emit("ws.status", state="connecting", url=url)
            try:
                async with ws_connect(url, proxy=None, open_timeout=5.0, max_size=16 * 1024 * 1024) as ws:
                    self._ws = ws
                    self._clock_t0 = time.monotonic()
                    self._send_queue = asyncio.Queue()

                    nonce = secrets.token_hex(24)  # 48 ASCII alphanumeric chars
                    create_data: dict[str, Any] = {
                        "client": self._client_name,
                        "displays": [_primary_display_info()],
                        "modes": ["dry-run", "background", "drive", "guide"],
                        "mode": mode,
                        "input_backend": "dry-run" if mode in ("dry-run", "guide") else "win32",
                        "capture": "screen",
                        "platform": "windows",
                        "confirmations": bool(confirm_risky),
                        "drive_consent": mode == "drive",
                        "capabilities": ["live", "say.stream", "drive.ask", "activity.log", "ax.query"],
                    }
                    if owner_token:
                        create_data["owner_nonce"] = nonce
                        create_data["owner_proof"] = compute_owner_proof(owner_token, OWNER_APP_ROLE, nonce)

                    await ws.send(json.dumps({"type": "session.create", "data": create_data}))

                    # Expect session.created first.
                    raw_first = await asyncio.wait_for(ws.recv(), timeout=10.0)
                    if not isinstance(raw_first, str):
                        raise ValueError("Expected JSON session.created frame")
                    env = json.loads(raw_first)
                    if env.get("type") != "session.created":
                        raise ValueError(f"Expected session.created, got {env.get('type')!r}")
                    sc_data = env.get("data") or {}
                    if owner_token:
                        expected_brain = compute_owner_proof(owner_token, OWNER_BRAIN_ROLE, nonce)
                        got_brain = sc_data.get("owner_proof") or ""
                        if not hmac.compare_digest(got_brain, expected_brain):
                            raise PermissionError("Brain failed owner proof verification")

                    self._session_id = sc_data.get("session")
                    self._connected = True
                    backoff = 0.5
                    self._emit("session.created", **sc_data)
                    self._emit("ws.status", state="ready", url=url)

                    writer = asyncio.create_task(self._writer_loop(ws, self._send_queue))
                    reader = asyncio.create_task(self._reader_loop(ws))
                    done, pending = await asyncio.wait(
                        {writer, reader},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for task in pending:
                        task.cancel()
                    for task in done:
                        exc = task.exception()
                        if exc is not None and not self._stop_event.is_set():
                            raise exc
            except Exception as exc:
                if self._stop_event.is_set():
                    break
                self._connected = False
                self._ws = None
                self._send_queue = None
                msg = redact(f"{type(exc).__name__}: {exc}")
                self._emit("ws.status", state="offline", error=msg)
                # Exponential backoff with cooperative stop check.
                steps = max(1, int(backoff / 0.1))
                for _ in range(steps):
                    if self._stop_event.is_set():
                        break
                    await asyncio.sleep(0.1)
                backoff = min(8.0, backoff * 2.0)
            else:
                self._connected = False
                self._ws = None
                self._send_queue = None
                if not self._stop_event.is_set():
                    self._emit("ws.status", state="offline", error="Disconnected")
                    await asyncio.sleep(0.5)

    async def _writer_loop(self, ws: Any, sq: "asyncio.Queue[str | bytes]") -> None:
        while not self._stop_event.is_set():
            item = await sq.get()
            await ws.send(item)

    async def _reader_loop(self, ws: Any) -> None:
        async for msg in ws:
            if isinstance(msg, bytes):
                unpacked = unpack_media_frame(msg)
                if unpacked is not None:
                    kind, ts, seq, payload = unpacked
                    if kind == MEDIA_VOICE_OUT:
                        played = self.speaker.feed(payload)
                        # Compute lightweight RMS level for the animated waveform.
                        level = 0.0
                        if payload:
                            import array

                            samples = array.array("h")
                            samples.frombytes(payload[: min(len(payload), 960) & ~1])
                            if samples:
                                level = min(1.0, (sum(abs(s) for s in samples) / len(samples)) / 8000.0)
                        self._emit("voice.out", ts=ts, seq=seq, size=len(payload), played=played, level=level)
                continue
            try:
                envelope = json.loads(msg)
            except ValueError:
                continue
            if not isinstance(envelope, dict):
                continue
            etype = envelope.get("type")
            data = envelope.get("data")
            if not isinstance(etype, str) or not isinstance(data, dict):
                continue
            await self._handle_brain_event(etype, data)

    _OVERLAY_PREFIXES = (
        "circle ",
        "arrow ",
        "highlight ",
        "box ",
        "ellipse ",
        "line ",
        "step ",
        "label ",
        "card ",
        "text ",
        "answer ",
        "clear",
        "point ",
        "ink ",
    )
    _EXEC_VERBS = frozenset(
        {"click", "double", "move", "drag", "scroll", "type", "press", "hold", "release", "wait", "open"}
    )

    def _ensure_windows_backend(self) -> tuple[Any, Any, Any, Any, Any]:
        """Lazily import and initialize WindowsBackend + command planner on Windows."""
        from .._win32 import ensure_dpi_aware
        from ..act.events import HeldState, plan_events, release_all
        from ..act.mapping import Mapping
        from ..act.windows import WindowsBackend
        from ..commands import parse_line

        try:
            ensure_dpi_aware()
        except RuntimeError:
            # Host GUI may already have initialized DPI awareness mode.
            pass
        if self._win_backend is None:
            self._win_backend = WindowsBackend()
        if self._held_state is None:
            self._held_state = HeldState()
        return self._win_backend, self._held_state, parse_line, plan_events, (Mapping, release_all)

    @staticmethod
    def _foreground_hwnd() -> int | None:
        if sys.platform != "win32":
            return None
        try:
            import ctypes

            user32 = ctypes.windll.user32
            user32.GetForegroundWindow.restype = ctypes.c_void_p
            hwnd = user32.GetForegroundWindow()
            return int(hwnd) if hwnd else None
        except Exception:
            return None

    def _current_mapping(self, mapping_cls: Any) -> Any:
        disp = _primary_display_info()
        dw = max(1, int(disp.get("width_pt") or 1920))
        dh = max(1, int(disp.get("height_pt") or 1080))
        ox, oy = disp.get("origin") or (0, 0)
        sw, sh = self._last_frame_size or (dw, dh)
        return mapping_cls(
            shot_w=max(1, int(sw)),
            shot_h=max(1, int(sh)),
            origin_x=float(ox),
            origin_y=float(oy),
            width_pt=float(dw),
            height_pt=float(dh),
            display_id=int(disp.get("id") or 1),
        )

    def _emit_draw_from_ink(self, data: dict[str, Any]) -> None:
        shape = str(data.get("shape") or "").strip().lower()
        if not shape:
            return
        if shape == "clear":
            self._emit("draw.item", kind="clear")
            return
        params = data.get("params") if isinstance(data.get("params"), dict) else {}
        color = str(data.get("color") or "#FF6233")
        ttl_ms = data.get("ttl_ms")
        ttl = (float(ttl_ms) / 1000.0) if isinstance(ttl_ms, (int, float)) and ttl_ms > 0 else 5.0
        item: dict[str, Any] = {
            "kind": "box" if shape == "rect" else shape,
            "color": color,
            "ttl": ttl,
        }
        for key in ("x", "y", "w", "h", "r", "x1", "y1", "x2", "y2", "step", "width"):
            if key in params and isinstance(params[key], (int, float)):
                item[key] = float(params[key])
        for key in ("label", "text", "item_id"):
            if key in params and params[key] is not None:
                item[key] = str(params[key])
        self._emit("draw.item", **item)

    def _emit_draw_from_command(self, parsed: Any) -> None:
        verb = getattr(parsed, "verb", "")
        args = getattr(parsed, "args", {}) or {}
        if verb == "clear":
            self._emit("draw.item", kind="clear")
        elif verb == "point_at":
            self._emit(
                "target",
                x=float(args.get("x", 0)),
                y=float(args.get("y", 0)),
                label=str(args.get("label") or ""),
            )
        elif verb in ("circle", "arrow", "highlight", "box", "ellipse", "line", "step", "label", "card", "text"):
            item: dict[str, Any] = {"kind": verb, "color": str(args.get("color") or "#FF6233")}
            for key in ("x", "y", "w", "h", "r", "x1", "y1", "x2", "y2", "step"):
                if key in args and isinstance(args[key], (int, float)):
                    item[key] = float(args[key])
            for key in ("label", "text"):
                if key in args and args[key] is not None:
                    item[key] = str(args[key])
            self._emit("draw.item", **item)

    def _execute_windows_command(self, cmd_id: Any, line: str, mode: str, now_at: float) -> dict[str, Any]:
        """Execute one command via WindowsBackend in drive/background mode."""
        if sys.platform != "win32":
            return {
                "cmd_id": cmd_id,
                "ok": False,
                "at": now_at,
                "error": "platform_unsupported",
                "observed": {"via": "noop", "planned": [line]},
            }
        if self._abort_exec.is_set():
            return {
                "cmd_id": cmd_id,
                "ok": False,
                "at": now_at,
                "error": "aborted",
                "observed": {"via": "win32", "aborted": True},
            }

        with self._exec_lock:
            try:
                backend, held, parse_line, plan_events, (mapping_cls, release_all) = self._ensure_windows_backend()
            except Exception as exc:
                return {
                    "cmd_id": cmd_id,
                    "ok": False,
                    "at": now_at,
                    "error": redact(f"backend_init_failed: {exc}"),
                    "observed": {"via": "win32", "planned": [line]},
                }

            mapping = self._current_mapping(mapping_cls)
            parsed = parse_line(line, width=mapping.shot_w, height=mapping.shot_h)
            if parsed is None:
                return {
                    "cmd_id": cmd_id,
                    "ok": False,
                    "at": now_at,
                    "error": "unparseable_command",
                    "observed": {"via": "win32", "planned": [line]},
                }
            if not hasattr(parsed, "verb"):
                reason = getattr(parsed, "reason", "rejected")
                return {
                    "cmd_id": cmd_id,
                    "ok": False,
                    "at": now_at,
                    "error": f"bad_command: {reason}",
                    "observed": {"via": "win32", "planned": [line]},
                }

            verb = parsed.verb
            if verb in ("clear", "point_at", "circle", "arrow", "highlight", "box", "ellipse", "line", "step", "label", "card", "text"):
                self._emit_draw_from_command(parsed)
                return {"cmd_id": cmd_id, "ok": True, "at": now_at, "observed": {"via": "overlay", "verb": verb}}

            if verb not in self._EXEC_VERBS:
                return {
                    "cmd_id": cmd_id,
                    "ok": False,
                    "at": now_at,
                    "error": "no_target_app",
                    "observed": {"via": "noop", "planned": [line], "verb": verb},
                }

            if verb == "open":
                args = parsed.args or {}
                target = str(args.get("text") or args.get("name") or args.get("target") or "").strip()
                if not target:
                    return {
                        "cmd_id": cmd_id,
                        "ok": False,
                        "at": now_at,
                        "error": "missing_open_target",
                        "observed": {"via": "win32", "verb": verb},
                    }
                try:
                    from ..act.win_window_ops import get_hwnd_exe, wait_for_app_window
                    from .fast_actions import APPS, execute_fast_action, match_fast_action

                    own_hwnds = tuple(self._own_hwnds_fn()) if self._own_hwnds_fn else ()
                    matched = match_fast_action(f"open {target}")
                    open_kind = str((matched or {}).get("kind") or "app")
                    if open_kind not in ("app", "folder", "url"):
                        open_kind = "app"
                    res = execute_fast_action(f"open {target}")
                    if res.matched and res.ok:
                        exe_hint = None
                        tlow = target.casefold()
                        if tlow in APPS and APPS[tlow].get("exe"):
                            exe_hint = str(APPS[tlow]["exe"])
                        if mode != "background" and open_kind == "app":
                            wait_for_app_window(
                                exe=exe_hint,
                                exclude_hwnds=own_hwnds,
                                timeout_s=2.4,
                                abort_check=self._abort_exec.is_set,
                            )
                        fg_now = self._foreground_hwnd()
                        opened_exe = get_hwnd_exe(fg_now) if fg_now else (exe_hint or target)
                        self._emit("caption", text=res.summary, kind="info")
                        return {
                            "cmd_id": cmd_id,
                            "ok": True,
                            "at": time.monotonic() - self._clock_t0,
                            "observed": {
                                "via": "fast_open",
                                "open": open_kind,
                                "opened_app": opened_exe or target,
                                "target": target,
                                "summary": res.summary,
                            },
                        }
                    return {
                        "cmd_id": cmd_id,
                        "ok": False,
                        "at": time.monotonic() - self._clock_t0,
                        "error": f"open_not_found: {target}",
                        "observed": {"via": "fast_open", "target": target, "detail": res.detail},
                    }
                except Exception as exc:
                    return {
                        "cmd_id": cmd_id,
                        "ok": False,
                        "at": time.monotonic() - self._clock_t0,
                        "error": redact(f"{type(exc).__name__}: {exc}"),
                        "observed": {"via": "fast_open", "target": target},
                    }

            from ..act.win_window_ops import (
                get_hwnd_exe,
                is_focus_ready_for_typing,
                smart_focus_window,
            )

            own_hwnds = tuple(self._own_hwnds_fn()) if self._own_hwnds_fn else ()
            fg_hwnd = self._foreground_hwnd()
            if (fg_hwnd is None or fg_hwnd in own_hwnds) and verb not in ("press", "hold", "release", "wait"):
                saved = self._target_hwnd_fn() if self._target_hwnd_fn else None
                if saved and smart_focus_window(saved, exclude_hwnds=own_hwnds, wait_s=0.4):
                    fg_hwnd = self._foreground_hwnd()
                else:
                    return {
                        "cmd_id": cmd_id,
                        "ok": False,
                        "at": now_at,
                        "error": "no_target_app",
                        "observed": {"via": "win32", "planned": [line], "verb": verb},
                    }

            if verb == "type":
                text_val = str((parsed.args or {}).get("text") or "")
                max_chars = getattr(backend, "max_type_chars", 1_000)
                if len(text_val) > max_chars:
                    return {
                        "cmd_id": cmd_id,
                        "ok": False,
                        "at": now_at,
                        "error": f"type_too_long: {len(text_val)} > {max_chars}",
                        "observed": {"via": "win32", "verb": verb},
                    }
                ready, reason = is_focus_ready_for_typing(fg_hwnd, exclude_hwnds=own_hwnds)
                if not ready:
                    return {
                        "cmd_id": cmd_id,
                        "ok": False,
                        "at": now_at,
                        "error": reason,
                        "observed": {"via": "win32", "verb": verb, "foreground_hwnd": fg_hwnd},
                    }

            # Emit visual target / ripple feedback in physical screen coordinates.
            try:
                args = parsed.args
                if verb in ("click", "double"):
                    gx, gy = mapping.to_global(args["x"], args["y"])
                    self._emit("target", x=gx, y=gy, label=verb)
                    self._emit("ripple", x=gx, y=gy, color="#FF6233")
                elif verb == "move":
                    gx, gy = mapping.to_global(args["x"], args["y"])
                    self._emit("target", x=gx, y=gy, label="move")
                elif verb == "drag":
                    gx1, gy1 = mapping.to_global(args["x1"], args["y1"])
                    gx2, gy2 = mapping.to_global(args["x2"], args["y2"])
                    self._emit("ripple", x=gx1, y=gy1, color="#5E9BFF")
                    self._emit("target", x=gx2, y=gy2, label="drag")
                elif verb == "scroll":
                    gx, gy = mapping.to_global(args["x"], args["y"])
                    self._emit("target", x=gx, y=gy, label="scroll")
            except Exception:
                pass

            try:
                events = plan_events(parsed, mapping, held)
                posted = 0
                for ev in events:
                    if self._abort_exec.is_set():
                        for rel_ev in release_all(held):
                            try:
                                backend.post(rel_ev)
                            except Exception:
                                pass
                        return {
                            "cmd_id": cmd_id,
                            "ok": False,
                            "at": time.monotonic() - self._clock_t0,
                            "error": "aborted",
                            "observed": {"via": "win32", "verb": verb, "posted": posted, "aborted": True},
                        }
                    if verb == "type" and own_hwnds:
                        cur_fg = self._foreground_hwnd()
                        if cur_fg in own_hwnds:
                            return {
                                "cmd_id": cmd_id,
                                "ok": False,
                                "at": time.monotonic() - self._clock_t0,
                                "error": "focus_lost",
                                "observed": {"via": "win32", "verb": verb, "posted": posted},
                            }
                    try:
                        backend.post(ev, abort_check=self._abort_exec.is_set)
                    except TypeError:
                        backend.post(ev)
                    posted += 1
                if verb == "drag":
                    try:
                        gx2, gy2 = mapping.to_global(parsed.args["x2"], parsed.args["y2"])
                        self._emit("ripple", x=gx2, y=gy2, color="#1FA971")
                    except Exception:
                        pass
                fg_after = self._foreground_hwnd()
                front_exe = get_hwnd_exe(fg_after) if fg_after else None
                if front_exe:
                    self._send_envelope("client.state", {"frontmost_app": front_exe, "held": []})
                return {
                    "cmd_id": cmd_id,
                    "ok": True,
                    "at": time.monotonic() - self._clock_t0,
                    "observed": {
                        "via": "win32",
                        "mode": mode,
                        "verb": verb,
                        "posted": posted,
                        "foreground_hwnd": fg_after or fg_hwnd,
                        "frontmost_app": front_exe,
                    },
                }
            except Exception as exc:
                for rel_ev in release_all(held):
                    try:
                        backend.post(rel_ev)
                    except Exception:
                        pass
                return {
                    "cmd_id": cmd_id,
                    "ok": False,
                    "at": time.monotonic() - self._clock_t0,
                    "error": redact(f"{type(exc).__name__}: {exc}"),
                    "observed": {
                        "via": "win32",
                        "mode": mode,
                        "verb": verb,
                        "foreground_hwnd": fg_hwnd,
                        "aborted": True,
                    },
                }

    def _run_commands_batch(self, cmds: list[Any]) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for cmd in cmds:
            if not isinstance(cmd, dict):
                continue
            cmd_id = cmd.get("cmd_id")
            line = str(cmd.get("line") or "")
            mode = str(cmd.get("mode") or self._mode)
            if not cmd_id:
                continue
            now_at = time.monotonic() - self._clock_t0
            if mode in ("dry-run", "guide"):
                results.append(
                    {
                        "cmd_id": cmd_id,
                        "ok": True,
                        "at": now_at,
                        "observed": {"via": "dry-run", "planned": [line]},
                    }
                )
            else:
                low = line.strip().lower()
                if low.startswith(self._OVERLAY_PREFIXES):
                    if sys.platform == "win32":
                        try:
                            from ..commands import parse_line

                            sw, sh = self._last_frame_size or (
                                int(_primary_display_info()["width_pt"]),
                                int(_primary_display_info()["height_pt"]),
                            )
                            parsed = parse_line(line, width=sw, height=sh)
                            if parsed is not None and hasattr(parsed, "verb"):
                                self._emit_draw_from_command(parsed)
                        except Exception:
                            pass
                    results.append({"cmd_id": cmd_id, "ok": True, "at": now_at, "observed": {"via": "overlay"}})
                else:
                    results.append(self._execute_windows_command(cmd_id, line, mode, now_at))
        return results

    def _collect_ax_snapshot(self, *, windows_only: bool = False, max_elements: int = 160) -> dict[str, Any]:
        """Collect visible window rects, popup/dialog rects, and small UI controls in frame pixels."""
        disp = _primary_display_info()
        dw = max(1, int(disp.get("width_pt") or 1920))
        dh = max(1, int(disp.get("height_pt") or 1080))
        ox, oy = disp.get("origin") or (0, 0)
        sw, sh = self._last_frame_size or (dw, dh)
        sx = sw / float(dw)
        sy = sh / float(dh)

        def to_frame(gx: float, gy: float, gw: float, gh: float) -> list[int]:
            fx = int(round((gx - ox) * sx))
            fy = int(round((gy - oy) * sy))
            fw = max(1, int(round(gw * sx)))
            fh = max(1, int(round(gh * sy)))
            return [fx, fy, fw, fh]

        windows: list[list[int]] = []
        elements: list[dict[str, Any]] = []
        if sys.platform != "win32":
            return {"windows": windows, "elements": elements, "frame": [sw, sh]}

        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            own = set(self._own_hwnds_fn()) if self._own_hwnds_fn else set()
            fg = self._foreground_hwnd()
            target_hwnd = (fg if fg and fg not in own else None) or (
                self._target_hwnd_fn() if self._target_hwnd_fn else None
            )

            popup_hwnds: list[int] = []
            WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            WS_POPUP = 0x80000000

            def _enum_top(hwnd: int, _lp: int) -> bool:
                hid = int(hwnd)
                if hid in own or not user32.IsWindowVisible(hid):
                    return True
                rect = wintypes.RECT()
                if not user32.GetWindowRect(hid, ctypes.byref(rect)):
                    return True
                gw = rect.right - rect.left
                gh = rect.bottom - rect.top
                if gw < 8 or gh < 8:
                    return True
                cls_buf = ctypes.create_unicode_buffer(64)
                user32.GetClassNameW(hid, cls_buf, 64)
                cls = cls_buf.value
                style = user32.GetWindowLongW(hid, -16) & 0xFFFFFFFF
                is_popup = bool(style & WS_POPUP) or cls in ("#32768", "#32770", "MozillaDropShadowWindowClass")
                if hid == target_hwnd or is_popup:
                    windows.append(to_frame(rect.left, rect.top, gw, gh))
                    if is_popup and hid != target_hwnd:
                        popup_hwnds.append(hid)
                return True

            user32.EnumWindows(WNDENUMPROC(_enum_top), 0)
            if windows_only:
                return {"windows": windows, "elements": elements, "frame": [sw, sh]}

            seen_boxes: set[tuple[int, int, int, int, str]] = set()
            scan_roots: list[tuple[int, bool]] = [(h, True) for h in popup_hwnds[:4]]
            if target_hwnd:
                scan_roots.append((target_hwnd, False))

            # Try UIA first (captures modern browser links, tiny icons, menu items, dialogs)
            try:
                import comtypes
                import comtypes.client

                try:
                    comtypes.CoInitialize()
                except Exception:
                    pass
                mod = comtypes.client.GetModule("UIAutomationCore.dll")
                uia = comtypes.client.CreateObject(mod.CUIAutomation, interface=mod.IUIAutomation)
                walker = uia.ControlViewWalker
                role_map = {
                    50000: "button",
                    50002: "checkbox",
                    50003: "combobox",
                    50004: "edit",
                    50005: "link",
                    50006: "image",
                    50007: "listitem",
                    50009: "menu",
                    50011: "menuitem",
                    50013: "radio",
                    50014: "scrollbar",
                    50015: "slider",
                    50018: "tab",
                    50019: "tab",
                    50020: "text",
                    50024: "treeitem",
                    50031: "button",
                }
                for root_hwnd, is_layer in scan_roots:
                    if len(elements) >= max_elements:
                        break
                    root_el = uia.ElementFromHandle(root_hwnd)
                    if not root_el:
                        continue
                    queue_els: list[tuple[Any, int]] = [(root_el, 0)]
                    visited = 0
                    while queue_els and len(elements) < max_elements and visited < 500:
                        cur_el, depth = queue_els.pop(0)
                        visited += 1
                        try:
                            ctype = int(cur_el.CurrentControlType)
                        except Exception:
                            ctype = 0
                        role = role_map.get(ctype)
                        if role is not None and depth > 0:
                            try:
                                r = cur_el.CurrentBoundingRectangle
                                gw = float(r.right - r.left)
                                gh = float(r.bottom - r.top)
                                if gw >= 4 and gh >= 4:
                                    title = str(cur_el.CurrentName or "").strip()
                                    if title or role in ("edit", "button", "link", "checkbox", "tab", "menuitem"):
                                        fx, fy, fw, fh = to_frame(float(r.left), float(r.top), gw, gh)
                                        key = (fx, fy, fw, fh, role)
                                        if key not in seen_boxes:
                                            seen_boxes.add(key)
                                            item: dict[str, Any] = {
                                                "role": role,
                                                "title": title[:80],
                                                "x": fx,
                                                "y": fy,
                                                "w": fw,
                                                "h": fh,
                                            }
                                            if is_layer:
                                                item["layer"] = True
                                            elements.append(item)
                            except Exception:
                                pass
                        if depth < 7:
                            try:
                                child = walker.GetFirstChildElement(cur_el)
                                siblings = 0
                                while child and siblings < 60:
                                    queue_els.append((child, depth + 1))
                                    child = walker.GetNextSiblingElement(child)
                                    siblings += 1
                            except Exception:
                                pass
            except Exception:
                pass

            # Win32 EnumChildWindows fallback for classic dialogs and small controls
            if len(elements) < 12:
                for root_hwnd, is_layer in scan_roots:
                    def _enum_child(ch: int, _lp: int) -> bool:
                        if len(elements) >= max_elements:
                            return False
                        cid = int(ch)
                        if not user32.IsWindowVisible(cid):
                            return True
                        r = wintypes.RECT()
                        if not user32.GetWindowRect(cid, ctypes.byref(r)):
                            return True
                        gw = float(r.right - r.left)
                        gh = float(r.bottom - r.top)
                        if gw < 4 or gh < 4:
                            return True
                        tlen = user32.GetWindowTextLengthW(cid)
                        title = ""
                        if tlen > 0:
                            tbuf = ctypes.create_unicode_buffer(min(128, tlen + 1))
                            user32.GetWindowTextW(cid, tbuf, len(tbuf))
                            title = tbuf.value.strip()
                        cbuf = ctypes.create_unicode_buffer(64)
                        user32.GetClassNameW(cid, cbuf, 64)
                        cls_low = cbuf.value.lower()
                        role = "button" if "button" in cls_low else ("edit" if "edit" in cls_low else ("link" if "link" in cls_low else "text"))
                        fx, fy, fw, fh = to_frame(float(r.left), float(r.top), gw, gh)
                        key = (fx, fy, fw, fh, role)
                        if key not in seen_boxes and (title or role in ("button", "edit")):
                            seen_boxes.add(key)
                            entry: dict[str, Any] = {"role": role, "title": title[:80], "x": fx, "y": fy, "w": fw, "h": fh}
                            if is_layer:
                                entry["layer"] = True
                            elements.append(entry)
                        return True

                    user32.EnumChildWindows(root_hwnd, WNDENUMPROC(_enum_child), 0)
        except Exception:
            pass

        return {"windows": windows, "elements": elements, "frame": [sw, sh]}

    async def _handle_brain_event(self, etype: str, data: dict[str, Any]) -> None:
        if etype == "ax.query":
            qid = data.get("query_id")
            if qid:
                win_only = bool(data.get("windows_only", False))
                snap = await asyncio.to_thread(self._collect_ax_snapshot, windows_only=win_only)
                self._send_envelope("ax.result", {"query_id": qid, **snap})
            return
        if etype == "task.updated":
            state = data.get("state")
            tid = data.get("task_id")
            if state == "active":
                self._active_task_id = tid
                self._abort_exec.clear()
            elif state in ("done", "stopped") and self._active_task_id == tid:
                self._active_task_id = None
        elif etype == "ink.draw":
            self._emit_draw_from_ink(data)
            data = {**data, "_drawn": True}
        elif etype == "say":
            text = str(data.get("text") or "").strip()
            if text:
                self._emit("caption", text=text, kind="say")
        elif etype == "say.partial":
            if not data.get("withdrawn"):
                text = str(data.get("text") or "").strip()
                if text:
                    self._emit("caption", text=text, kind="say")
        elif etype == "live.activity":
            if data.get("interrupted"):
                self.speaker.flush()
        elif etype == "live.transcript":
            text = str(data.get("text") or "").strip()
            role = str(data.get("role") or "agent").strip().lower()
            if text:
                self._emit("caption", text=text, kind="hear" if role == "user" else "say")
        elif etype == "computer.commands":
            cmds = data.get("cmds") or []
            needs_exec = any(
                isinstance(c, dict)
                and str(c.get("mode") or self._mode) not in ("dry-run", "guide")
                and not str(c.get("line") or "").strip().lower().startswith(self._OVERLAY_PREFIXES)
                for c in cmds
            )
            if needs_exec and sys.platform == "win32":
                async def _dispatch_batch() -> None:
                    results = await asyncio.to_thread(self._run_commands_batch, cmds)
                    if results:
                        for r in results:
                            if not r.get("ok"):
                                self._emit("cmd.failed", cmd_id=r.get("cmd_id"), error=str(r.get("error") or "failed"))
                        self._send_envelope("computer.command.results", {"results": results})

                asyncio.create_task(_dispatch_batch())
            else:
                results = self._run_commands_batch(cmds)
                if results:
                    for r in results:
                        if not r.get("ok"):
                            self._emit("cmd.failed", cmd_id=r.get("cmd_id"), error=str(r.get("error") or "failed"))
                    self._send_envelope("computer.command.results", {"results": results})

        self._emit(etype, **data)
