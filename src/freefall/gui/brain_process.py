"""Manages the local ``freefall serve`` child brain process cleanly."""

from __future__ import annotations

import collections
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from ..config import DEFAULT_KEY_ENVS, check_base_url
from ..redact import redact
from .non_display_manager import register_protected_pid, unregister_protected_pid
from .storage import GuiSettings, KeyStore, build_provider_spec, get_provider_info

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
PORT_PROBE_SPAN = 11  # port..port+10 inclusive
LOG_BUFFER_LINES = 600

# All known API key env var names stripped before injecting DPAPI-stored keys.
_ALL_KEY_ENVS: frozenset[str] = frozenset(
    name for names in DEFAULT_KEY_ENVS.values() for name in names
)


def _is_port_free(host: str, port: int) -> bool:
    """Return True if ``host:port`` can be bound right now."""
    family = socket.AF_INET6 if ":" in host and not host.startswith("[") else socket.AF_INET
    bind_host = host.strip("[]") or "127.0.0.1"
    try:
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.2)
            sock.bind((bind_host, port))
        return True
    except OSError:
        return False


def pick_free_port(host: str, preferred_port: int, span: int = PORT_PROBE_SPAN) -> int:
    """Probe ``preferred_port..preferred_port+span-1`` and return the first free port."""
    base = max(1, min(65535, int(preferred_port)))
    for offset in range(max(1, span)):
        candidate = base + offset
        if candidate > 65535:
            break
        if _is_port_free(host, candidate):
            return candidate
    raise OSError(f"No free port found in range {base}..{min(65535, base + span - 1)} on {host}")


class BrainProcess:
    """Owns the lifecycle of the local ``freefall.cli serve`` subprocess."""

    def __init__(
        self,
        settings: GuiSettings,
        key_store: KeyStore,
        on_log: Callable[[str], None] | None = None,
        on_exit: Callable[[int | None], None] | None = None,
    ) -> None:
        self._settings = settings.normalized()
        self._key_store = key_store
        self._on_log = on_log
        self._on_exit = on_exit

        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._reader_thread: threading.Thread | None = None
        self._logs: collections.deque[str] = collections.deque(maxlen=LOG_BUFFER_LINES)
        self._ready_event = threading.Event()
        self._stopping = False

        self.host: str = self._settings.host
        self.port: int = self._settings.port
        self.owner_token: str | None = None
        self.provider_spec: str = build_provider_spec(self._settings.provider, self._settings.model)
        self.last_error: str | None = None

    @property
    def ws_url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host and not self.host.startswith("[") else self.host
        return f"ws://{host}:{self.port}/v1/session"

    def update_settings(self, settings: GuiSettings) -> None:
        with self._lock:
            self._settings = settings.normalized()
            self.provider_spec = build_provider_spec(self._settings.provider, self._settings.model)

    def recent_logs(self) -> list[str]:
        with self._lock:
            return list(self._logs)

    def clear_logs(self) -> None:
        with self._lock:
            self._logs.clear()

    def _append_log(self, line: str) -> None:
        clean = redact(line.rstrip("\r\n"))
        if not clean:
            return
        stamp = time.strftime("%H:%M:%S")
        formatted = f"[{stamp}] {clean}"
        with self._lock:
            self._logs.append(formatted)
        if "brain listening on " in clean.lower():
            self._ready_event.set()
        if self._on_log is not None:
            try:
                self._on_log(formatted)
            except Exception:
                pass

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def _build_env(self, settings: GuiSettings, owner_token: str) -> dict[str, str]:
        env = os.environ.copy()
        # Strip inherited API keys so only DPAPI-stored keys reach the brain.
        for key_name in _ALL_KEY_ENVS:
            env.pop(key_name, None)

        stored_keys = self._key_store.load_all()
        supplied_names: list[str] = []
        for env_name, secret in stored_keys.items():
            if secret:
                env[env_name] = secret
                supplied_names.append(env_name)

        # Names only (never secret values) — matches cli.APP_KEYS_ENV contract.
        env["FREEFALL_APP_KEYS"] = ",".join(sorted(supplied_names))
        env["FREEFALL_OWNER_TOKEN"] = owner_token
        env["FREEFALL_EXIT_WITH_APP"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        # Ensure src/ is importable even if running from a source checkout without editable install.
        repo_src = str(Path(__file__).resolve().parent.parent.parent)
        existing_pp = env.get("PYTHONPATH", "")
        if repo_src not in existing_pp.split(os.pathsep):
            env["PYTHONPATH"] = f"{repo_src}{os.pathsep}{existing_pp}" if existing_pp else repo_src

        # Pass FREEFALL_<VENDOR>_BASE_URL for every non-fake provider when a custom URL
        # is configured (or when a preset like Groq overrides the vendor's default URL).
        info = get_provider_info(settings.provider)
        if info.vendor != "fake":
            user_url = settings.base_url.strip()
            default_url = (info.default_base_url or "").strip()
            effective_url = user_url or (default_url if info.id != info.vendor else "")
            if effective_url:
                try:
                    check_base_url(info.vendor, effective_url)
                except ValueError as exc:
                    self._append_log(f"warning: custom base URL ignored: {exc}")
                else:
                    env_key = f"FREEFALL_{info.vendor.upper().replace('-', '_')}_BASE_URL"
                    env[env_key] = effective_url

        return env

    def start(self, wait_timeout: float = 0.0) -> int:
        """Start ``freefall serve`` on the first free port in ``port..port+10``."""
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return self.port
            settings = self._settings
            self._stopping = False
            self.last_error = None
            self._ready_event.clear()

        try:
            chosen_port = pick_free_port(settings.host, settings.port, PORT_PROBE_SPAN)
        except OSError as exc:
            self.last_error = str(exc)
            self._append_log(f"error: {exc}")
            raise

        spec = build_provider_spec(settings.provider, settings.model)
        owner_token = secrets.token_hex(32)
        env = self._build_env(settings, owner_token)

        base_cmd = (
            [sys.executable, "--brain-serve"]
            if getattr(sys, "frozen", False)
            else [sys.executable, "-m", "freefall.cli"]
        )
        cmd = [
            *base_cmd,
            "serve",
            "--host",
            settings.host,
            "--port",
            str(chosen_port),
            "--app-provider",
            spec,
        ]
        if settings.stt_provider and settings.stt_provider != "off":
            cmd.extend(["--stt", settings.stt_provider])
        if settings.stt_language and settings.stt_language != "auto":
            cmd.extend(["--stt-language", settings.stt_language])

        self._append_log(
            f"starting brain: {settings.host}:{chosen_port} provider={spec}"
            + (f" (port {settings.port} busy)" if chosen_port != settings.port else "")
        )

        creationflags = CREATE_NO_WINDOW
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                creationflags=creationflags,
            )
        except OSError as exc:
            self.last_error = f"Failed to launch brain process: {exc}"
            self._append_log(f"error: {self.last_error}")
            raise

        with self._lock:
            self._proc = proc
            self.host = settings.host
            self.port = chosen_port
            self.owner_token = owner_token
            self.provider_spec = spec
        register_protected_pid(proc.pid)

        reader = threading.Thread(
            target=self._read_output,
            args=(proc,),
            name="freefall-brain-logs",
            daemon=True,
        )
        self._reader_thread = reader
        reader.start()

        if wait_timeout > 0:
            self.wait_ready(wait_timeout)
        return chosen_port

    def wait_ready(self, timeout: float = 8.0) -> bool:
        """Wait until the brain reports listening or exits."""
        deadline = time.monotonic() + max(0.1, timeout)
        while time.monotonic() < deadline:
            if self._ready_event.is_set():
                return True
            if not self.is_running():
                return False
            # Also probe TCP socket in case stdout was buffered.
            if self._can_connect_tcp(self.host, self.port):
                self._ready_event.set()
                return True
            time.sleep(0.1)
        return self._ready_event.is_set()

    @staticmethod
    def _can_connect_tcp(host: str, port: int) -> bool:
        bind_host = host.strip("[]") or "127.0.0.1"
        try:
            with socket.create_connection((bind_host, port), timeout=0.15):
                return True
        except OSError:
            return False

    def _read_output(self, proc: subprocess.Popen[str]) -> None:
        stream = proc.stdout
        if stream is not None:
            try:
                for line in stream:
                    self._append_log(line)
            except Exception:
                pass
        code = proc.wait()
        unregister_protected_pid(proc.pid)
        with self._lock:
            was_stopping = self._stopping
            if self._proc is proc:
                self._proc = None
        if not was_stopping:
            self._append_log(f"brain exited unexpectedly (code={code})")
        else:
            self._append_log(f"brain stopped (code={code})")
        if self._on_exit is not None:
            try:
                self._on_exit(code)
            except Exception:
                pass

    def stop(self, timeout: float = 3.0) -> None:
        """Gracefully stop the brain by closing stdin (triggers FREEFALL_EXIT_WITH_APP)."""
        with self._lock:
            proc = self._proc
            self._stopping = True
        if proc is None:
            return

        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass

        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        finally:
            with self._lock:
                if self._proc is proc:
                    self._proc = None
                self.owner_token = None
            self._ready_event.clear()

    def restart(self, settings: GuiSettings | None = None, wait_timeout: float = 0.0) -> int:
        """Stop cleanly, optionally apply new settings, and relaunch."""
        self.stop()
        if settings is not None:
            self.update_settings(settings)
        return self.start(wait_timeout=wait_timeout)
