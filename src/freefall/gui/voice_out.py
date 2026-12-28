"""Real-time audio output for SkyBlitz Windows GUI.

Provides:
1. ``OptionalSpeakerPlayer`` — streams 24 kHz mono PCM16 frames from Gemini Live
   (``MEDIA_VOICE_OUT``) gaplessly via ``sounddevice.RawOutputStream`` with
   instant ``flush()`` on barge-in interruption.
2. ``WindowsTTS`` — non-blocking Windows SAPI (``SAPI.SpVoice``) speech synthesis
   fallback for non-Live ``say`` text replies.
"""

from __future__ import annotations

import collections
import importlib.util
import queue
import sys
import threading
from typing import Any


class OptionalSpeakerPlayer:
    """Gapless 24 kHz mono PCM16 audio output using ``sounddevice``."""

    SAMPLE_RATE = 24000

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buf = bytearray()
        self._stream: Any = None
        self._enabled = True

    @staticmethod
    def is_available() -> bool:
        return importlib.util.find_spec("sounddevice") is not None

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self.flush()

    def _ensure_stream(self) -> bool:
        if self._stream is not None:
            return True
        if not self.is_available():
            return False
        try:
            import sounddevice as sd

            def _cb(outdata: Any, frames: int, time_info: Any, status: Any) -> None:
                del time_info, status
                need = frames * 2  # int16 mono = 2 bytes/frame
                with self._lock:
                    avail = len(self._buf)
                    if avail >= need:
                        outdata[:] = self._buf[:need]
                        del self._buf[:need]
                    elif avail > 0:
                        outdata[:avail] = self._buf
                        outdata[avail:] = b"\x00" * (need - avail)
                        self._buf.clear()
                    else:
                        outdata[:] = b"\x00" * need

            self._stream = sd.RawOutputStream(
                samplerate=self.SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=480,  # 20 ms low-latency playback frames
                callback=_cb,
            )
            self._stream.start()
            return True
        except Exception:
            self._stream = None
            return False

    def feed(self, pcm16: bytes) -> bool:
        """Append 24 kHz mono PCM16 bytes to the playback buffer."""
        if not self._enabled or not pcm16:
            return False
        if not self._ensure_stream():
            return False
        with self._lock:
            # Cap queued backlog at ~8 seconds so stale audio never builds up.
            max_bytes = self.SAMPLE_RATE * 2 * 8
            if len(self._buf) + len(pcm16) > max_bytes:
                drop = len(self._buf) + len(pcm16) - max_bytes
                del self._buf[:drop]
            self._buf.extend(pcm16)
        return True

    def flush(self) -> None:
        """Drop any unplayed audio immediately (e.g., on user barge-in)."""
        with self._lock:
            self._buf.clear()

    def close(self) -> None:
        self.flush()
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass


class WindowsTTS:
    """Non-blocking Windows SAPI text-to-speech worker for text ``say`` replies."""

    def __init__(self) -> None:
        self._queue: queue.Queue[str | None] = queue.Queue(maxsize=32)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._enabled = True
        self._voice_lock = threading.Lock()
        self._active_voice: Any = None

    @staticmethod
    def is_available() -> bool:
        return sys.platform == "win32"

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self.stop_speaking()

    def _ensure_worker(self) -> None:
        if sys.platform != "win32" or self._stop.is_set():
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._worker, name="freefall-tts", daemon=True)
        self._thread.start()

    def speak(self, text: str) -> None:
        if not self._enabled or sys.platform != "win32" or self._stop.is_set():
            return
        clean = " ".join((text or "").strip().split())
        if not clean:
            return
        # Keep spoken messages concise and avoid reading giant logs/code blocks.
        if len(clean) > 400:
            clean = clean[:397] + "..."
        self._ensure_worker()
        # Drain older queued items so only the latest reply plays.
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        try:
            self._queue.put_nowait(clean)
        except queue.Full:
            pass

    def stop_speaking(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        with self._voice_lock:
            v = self._active_voice
            if v is not None:
                try:
                    # SVSFlagsAsync = 1 | SVSFPurgeBeforeSpeak = 2
                    v.Speak("", 3)
                except Exception:
                    pass

    def close(self) -> None:
        self._stop.set()
        self.stop_speaking()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None

    def _worker(self) -> None:
        pythoncom = None
        voice = None
        try:
            import pythoncom as _pythoncom  # type: ignore[import-not-found]
            import win32com.client  # type: ignore[import-not-found]

            pythoncom = _pythoncom
            pythoncom.CoInitialize()
            voice = win32com.client.Dispatch("SAPI.SpVoice")
            voice.Rate = 1
            with self._voice_lock:
                self._active_voice = voice
        except Exception:
            if pythoncom is not None:
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    pass
            return

        try:
            while not self._stop.is_set():
                try:
                    text = self._queue.get(timeout=0.5)
                except queue.Empty:
                    continue
                if text is None or self._stop.is_set():
                    break
                if not self._enabled:
                    continue
                try:
                    # SVSFlagsAsync (1) | SVSFPurgeBeforeSpeak (2) = 3
                    voice.Speak(text, 3)
                except Exception:
                    pass
        finally:
            with self._voice_lock:
                self._active_voice = None
            if pythoncom is not None:
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    pass
