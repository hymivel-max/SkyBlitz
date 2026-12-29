"""Windows persistence and DPAPI-encrypted API key storage for SkyBlitz GUI.

Data directory: ``%LOCALAPPDATA%\\SkyBlitz\\`` on Windows (fallback ``~/.skyblitz/``),
hardened with ``freefall.private_dir.ensure_private_dir``.

API keys are NEVER written in plaintext: on Windows they are encrypted using
``CryptProtectData`` / ``CryptUnprotectData`` (DPAPI via ``ctypes`` ``crypt32.dll``)
bound to the current Windows user account and stored as base64 in
``gui_keys.dpapi.json``.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import ssl
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..private_dir import ensure_private_dir
from ..redact import redact

HISTORY_LIMIT = 200
VALID_MODES = ("dry-run", "background", "drive", "guide")


class KeyStorageError(RuntimeError):
    """Raised when secure API key encryption/decryption is unavailable."""


# --------------------------------------------------------------- Provider catalog

@dataclass(frozen=True)
class ProviderInfo:
    id: str
    display_name: str
    vendor: str
    key_env: str | None
    default_model: str
    suggested_models: tuple[str, ...]
    default_base_url: str | None = None
    custom_url: bool = False
    is_local: bool = False
    needs_key: bool = True
    description: str = ""


BUILTIN_PROVIDERS: tuple[ProviderInfo, ...] = (
    ProviderInfo(
        id="gemini",
        display_name="Gemini",
        vendor="gemini",
        key_env="GEMINI_API_KEY",
        default_model="gemini-3.5-flash-lite",
        suggested_models=("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-2.5-flash", "gemini-3-flash-preview"),
        default_base_url="https://generativelanguage.googleapis.com/v1beta",
        custom_url=True,
        description="Google Gemini API (fast multimodal vision)",
    ),
    ProviderInfo(
        id="openai",
        display_name="OpenAI",
        vendor="openai",
        key_env="OPENAI_API_KEY",
        default_model="gpt-4.1-mini",
        suggested_models=("gpt-6-luna", "gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini", "gpt-4o"),
        default_base_url="https://api.openai.com/v1",
        custom_url=True,
        description="OpenAI Responses API",
    ),
    ProviderInfo(
        id="anthropic",
        display_name="Anthropic",
        vendor="anthropic",
        key_env="ANTHROPIC_API_KEY",
        default_model="claude-haiku-4-5",
        suggested_models=("claude-haiku-5-5", "claude-haiku-4-5", "claude-sonnet-4-5"),
        default_base_url="https://api.anthropic.com/v1",
        custom_url=True,
        description="Anthropic Claude Messages API",
    ),
    ProviderInfo(
        id="openrouter",
        display_name="OpenRouter",
        vendor="openrouter",
        key_env="OPENROUTER_API_KEY",
        default_model="anthropic/claude-haiku-5.5",
        suggested_models=(
            "anthropic/claude-haiku-5.5",
            "google/gemini-3.1-flash-lite",
            "openai/gpt-4o-mini",
            "qwen/qwen2.5-vl-72b-instruct",
        ),
        default_base_url="https://openrouter.ai/api/v1",
        custom_url=True,
        description="Unified multi-vendor gateway",
    ),
    ProviderInfo(
        id="deepseek",
        display_name="DeepSeek",
        vendor="deepseek",
        key_env="DEEPSEEK_API_KEY",
        default_model="deepseek-flash",
        suggested_models=("deepseek-flash", "deepseek-chat", "deepseek-reasoner"),
        default_base_url="https://api.deepseek.com",
        custom_url=True,
        description="DeepSeek API",
    ),
    ProviderInfo(
        id="groq",
        display_name="Groq (OpenAI-compat)",
        vendor="openai-compatible",
        key_env="OPENAI_COMPATIBLE_API_KEY",
        default_model="meta-llama/llama-4-scout-17b-16e-instruct",
        suggested_models=(
            "meta-llama/llama-4-scout-17b-16e-instruct",
            "meta-llama/llama-4-maverick-17b-128e-instruct",
        ),
        default_base_url="https://api.groq.com/openai/v1",
        custom_url=True,
        description="Fast third-party OpenAI-compatible endpoint",
    ),
    ProviderInfo(
        id="ollama",
        display_name="Ollama (Local)",
        vendor="ollama",
        key_env="OLLAMA_API_KEY",
        default_model="qwen2.5vl:7b",
        suggested_models=("qwen2.5vl:7b", "llama3.2-vision:11b", "gemma3:12b"),
        default_base_url="http://localhost:11434/v1",
        custom_url=True,
        is_local=True,
        needs_key=False,
        description="Local Ollama server (no key required)",
    ),
    ProviderInfo(
        id="lmstudio",
        display_name="LM Studio (Local)",
        vendor="lmstudio",
        key_env="OPENAI_COMPATIBLE_API_KEY",
        default_model="local-model",
        suggested_models=("local-model",),
        default_base_url="http://localhost:1234/v1",
        custom_url=True,
        is_local=True,
        needs_key=False,
        description="Local LM Studio OpenAI-compatible server",
    ),
    ProviderInfo(
        id="vllm",
        display_name="vLLM (Local)",
        vendor="vllm",
        key_env="OPENAI_COMPATIBLE_API_KEY",
        default_model="local-model",
        suggested_models=("local-model",),
        default_base_url="http://localhost:8000/v1",
        custom_url=True,
        is_local=True,
        needs_key=False,
        description="Local vLLM OpenAI-compatible server",
    ),
    ProviderInfo(
        id="openai-compatible",
        display_name="Custom OpenAI-compatible",
        vendor="openai-compatible",
        key_env="OPENAI_COMPATIBLE_API_KEY",
        default_model="",
        suggested_models=(),
        default_base_url="https://api.openai.com/v1",
        custom_url=True,
        needs_key=False,
        description="Any OpenAI-compatible third-party API URL",
    ),
    ProviderInfo(
        id="fake",
        display_name="Demo (Offline scripted)",
        vendor="fake",
        key_env=None,
        default_model="demo",
        suggested_models=("demo",),
        is_local=True,
        needs_key=False,
        description="Built-in dry-run demo brain (no network or key)",
    ),
)


def _read_json_safe(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_provider_catalog() -> list[ProviderInfo]:
    """Return provider catalog enriched with ``tested_models.json`` if present."""
    pkg_dir = Path(__file__).resolve().parent.parent
    tested = _read_json_safe(pkg_dir / "tested_models.json").get("models", {})
    picks = _read_json_safe(pkg_dir / "model_picks.json").get("providers", {})

    enriched: list[ProviderInfo] = []
    for info in BUILTIN_PROVIDERS:
        extras: list[str] = []
        if isinstance(tested, dict):
            tested_list = tested.get(info.id) or tested.get(info.vendor) or []
            if isinstance(tested_list, list):
                extras.extend(m for m in tested_list if isinstance(m, str) and m.strip())
        if isinstance(picks, dict):
            p_entry = picks.get(info.id)
            if isinstance(p_entry, dict):
                best = p_entry.get("best_overall")
                if isinstance(best, dict) and isinstance(best.get("model"), str):
                    extras.append(best["model"])
        merged: list[str] = []
        for m in [*extras, *info.suggested_models]:
            if m and m not in merged:
                merged.append(m)
        default_model = info.default_model or (merged[0] if merged else "")
        enriched.append(
            ProviderInfo(
                id=info.id,
                display_name=info.display_name,
                vendor=info.vendor,
                key_env=info.key_env,
                default_model=default_model,
                suggested_models=tuple(merged),
                default_base_url=info.default_base_url,
                custom_url=info.custom_url,
                is_local=info.is_local,
                needs_key=info.needs_key,
                description=info.description,
            )
        )
    return enriched


def get_provider_info(provider_id: str, catalog: list[ProviderInfo] | None = None) -> ProviderInfo:
    cat = catalog or load_provider_catalog()
    key = (provider_id or "").strip().lower()
    for p in cat:
        if p.id == key or p.display_name.lower() == key:
            return p
    return cat[0]


def build_provider_spec(provider_id: str, model: str, catalog: list[ProviderInfo] | None = None) -> str:
    """Build SkyBlitz's ``vendor:model`` spec string."""
    info = get_provider_info(provider_id, catalog)
    clean_model = (model or info.default_model).strip()
    if info.vendor == "fake":
        return f"fake:{clean_model or 'demo'}"
    if not clean_model:
        return f"{info.vendor}:"
    return f"{info.vendor}:{clean_model}"


# --------------------------------------------------------------- Reachability & pre-warming

def _scrub_secret(text: str, secret: str | None) -> str:
    cleaned = str(text or "")
    if secret and secret in cleaned:
        cleaned = cleaned.replace(secret, "[redacted]")
    return redact(cleaned)


def _effective_base_url(provider_id: str, base_url: str = "") -> tuple[ProviderInfo, str]:
    info = get_provider_info(provider_id)
    url = (base_url or "").strip() or (info.default_base_url or "")
    return info, url.rstrip("/")


def _is_loopback_host(host: str | None) -> bool:
    name = (host or "").strip("[]").lower().rstrip(".")
    return name in ("localhost", "127.0.0.1", "::1")


def _provider_ssl_context(*, trust_env: bool = True) -> ssl.SSLContext:
    """Return an SSLContext for httpx without failing when certifi CA file is absent."""
    if trust_env:
        env_file = (os.environ.get("SSL_CERT_FILE") or "").strip()
        if env_file and os.path.isfile(env_file):
            try:
                return ssl.create_default_context(cafile=env_file)
            except OSError:
                pass
        env_dir = (os.environ.get("SSL_CERT_DIR") or "").strip()
        if env_dir and os.path.isdir(env_dir):
            try:
                return ssl.create_default_context(capath=env_dir)
            except OSError:
                pass
    try:
        import certifi

        ca = certifi.where()
        if ca and os.path.isfile(ca):
            return ssl.create_default_context(cafile=ca)
    except (ImportError, OSError):
        pass
    return ssl.create_default_context()


def test_provider_connection(
    provider_id: str,
    model: str = "",
    base_url: str = "",
    api_key: str | None = None,
    timeout: float = 6.0,
) -> tuple[bool, str, float]:
    """Check HTTP reachability and latency (ms) for a provider without exposing secrets.

    Supports OpenAI, Gemini, Anthropic/Claude, OpenRouter, DeepSeek, Groq,
    Ollama, LM Studio, vLLM, and any arbitrary OpenAI-compatible ``base_url``.
    Returns ``(ok, message, elapsed_ms)``.
    """
    info, url = _effective_base_url(provider_id, base_url)
    if info.vendor == "fake":
        return True, "Demo offline mode ready", 0.1

    if not url:
        return False, "Base URL is empty", 0.0

    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        _ = parts.port
    except ValueError:
        return False, "Invalid Base URL", 0.0

    if parts.scheme not in ("http", "https") or not host:
        return False, "Base URL must start with http:// or https://", 0.0
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return False, "Base URL must not contain embedded credentials", 0.0

    try:
        import httpx
    except ImportError:
        return False, "httpx is not installed", 0.0

    clean_key = (api_key or "").strip()
    vendor = info.vendor
    headers: dict[str, str] = {"Accept": "application/json"}
    if vendor == "gemini":
        probe_url = f"{url}/models"
        if clean_key:
            headers["x-goog-api-key"] = clean_key
    elif vendor == "anthropic":
        probe_url = f"{url}/models"
        headers["anthropic-version"] = "2023-06-01"
        if clean_key:
            headers["x-api-key"] = clean_key
    else:
        probe_url = f"{url}/models"
        if clean_key:
            headers["Authorization"] = f"Bearer {clean_key}"

    is_local = _is_loopback_host(host)
    t0 = time.perf_counter()
    try:
        with httpx.Client(
            timeout=max(0.5, float(timeout)),
            follow_redirects=True,
            trust_env=not is_local,
            verify=_provider_ssl_context(trust_env=not is_local),
        ) as client:
            resp = client.get(probe_url, headers=headers)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
    except httpx.TimeoutException:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return False, f"Timed out reaching {host}", elapsed_ms
    except httpx.ConnectError:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return False, f"Could not reach {host} (connection failed)", elapsed_ms
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return False, _scrub_secret(f"{type(exc).__name__}: {exc}", clean_key), elapsed_ms

    status = resp.status_code
    if 200 <= status < 300:
        detail = f"HTTP {status}"
        try:
            payload = resp.json()
            items = None
            if isinstance(payload, dict):
                if isinstance(payload.get("data"), list):
                    items = payload["data"]
                elif isinstance(payload.get("models"), list):
                    items = payload["models"]
            if items is not None:
                count = len(items)
                clean_model = (model or "").strip()
                if clean_model:
                    names = {
                        str(entry.get("id") or entry.get("name") or "")
                        for entry in items
                        if isinstance(entry, dict)
                    }
                    found = clean_model in names or any(n.endswith(f"/{clean_model}") for n in names)
                    detail = f"{count} models · {'model found' if found else 'connected'}"
                else:
                    detail = f"{count} models"
        except Exception:
            pass
        return True, f"OK ({detail})", elapsed_ms

    if status in (401, 403):
        if info.needs_key and not clean_key:
            return False, f"API key required (HTTP {status})", elapsed_ms
        return False, f"Auth failed (HTTP {status}) — check API key", elapsed_ms
    if status == 404:
        return False, f"HTTP 404 at /models — verify Base URL ({host})", elapsed_ms
    return False, f"HTTP {status} from {host}", elapsed_ms


def warm_provider_origin(
    provider_id: str,
    base_url: str = "",
    timeout: float = 3.0,
) -> tuple[bool, float]:
    """Perform a credential-free HEAD warm-up to prime DNS/TCP/TLS for the provider."""
    info, url = _effective_base_url(provider_id, base_url)
    if info.vendor == "fake" or not url:
        return False, 0.0
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return False, 0.0
        origin = f"{parts.scheme}://{parts.netloc}/"
        is_local = _is_loopback_host(parts.hostname)
    except ValueError:
        return False, 0.0

    try:
        import httpx
    except ImportError:
        return False, 0.0

    t0 = time.perf_counter()
    try:
        with httpx.Client(
            timeout=max(0.5, float(timeout)),
            follow_redirects=False,
            trust_env=not is_local,
            verify=_provider_ssl_context(trust_env=not is_local),
        ) as client:
            client.head(origin)
        return True, (time.perf_counter() - t0) * 1000.0
    except Exception:
        return False, (time.perf_counter() - t0) * 1000.0


# --------------------------------------------------------------- Paths & atomic IO

_LEGACY_MIGRATED_MARKER = ".freefall_migrated"
_MIGRATED_FILES = ("gui_settings.json", "gui_keys.dpapi.json", "gui_history.json")


def _copy_missing_tree(src_dir: Path, dst_dir: Path) -> None:
    """Copy missing files from *src_dir* into *dst_dir* without overwriting existing ones."""
    if src_dir.is_symlink() or not src_dir.is_dir():
        return
    for root, _dirs, files in os.walk(src_dir, followlinks=False):
        root_path = Path(root)
        target_sub = dst_dir / root_path.relative_to(src_dir)
        try:
            target_sub.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        for name in files:
            src_file = root_path / name
            dst_file = target_sub / name
            if src_file.is_symlink() or not src_file.is_file() or dst_file.exists() or dst_file.is_symlink():
                continue
            try:
                shutil.copy2(src_file, dst_file)
            except OSError:
                continue


def _legacy_data_dir_for(target_dir: Path) -> Path | None:
    if target_dir.name == "SkyBlitz":
        return target_dir.parent / "Freefall"
    if target_dir.name == ".skyblitz":
        return target_dir.parent / ".freefall"
    return None


def _migrate_legacy_data_dir(target_dir: Path) -> None:
    """One-time safe copy of legacy Freefall GUI files and skills into *target_dir*."""
    marker = target_dir / _LEGACY_MIGRATED_MARKER
    if marker.exists():
        return
    legacy_dir = _legacy_data_dir_for(target_dir)
    if legacy_dir is None or legacy_dir.is_symlink() or not legacy_dir.is_dir():
        return
    try:
        if legacy_dir.resolve() == target_dir.resolve():
            return
    except OSError:
        pass

    for filename in _MIGRATED_FILES:
        src = legacy_dir / filename
        dst = target_dir / filename
        if src.is_symlink() or not src.is_file() or dst.exists() or dst.is_symlink():
            continue
        try:
            shutil.copy2(src, dst)
        except OSError:
            continue

    skills_sources = [legacy_dir / "skills"]
    if target_dir.name == ".skyblitz":
        skills_sources.append(legacy_dir / "Freefall" / "skills")
    for skills_src in skills_sources:
        _copy_missing_tree(skills_src, target_dir / "skills")

    try:
        marker.write_text("migrated\n", encoding="utf-8")
        if sys.platform != "win32":
            os.chmod(marker, 0o600)
    except OSError:
        pass


def gui_data_dir() -> Path:
    """Return the owner-private SkyBlitz GUI storage directory."""
    if sys.platform == "win32":
        local_app_data = (os.environ.get("LOCALAPPDATA") or "").strip()
        if local_app_data:
            path = Path(local_app_data) / "SkyBlitz"
        else:
            path = Path.home() / ".skyblitz"
    else:
        path = Path.home() / ".skyblitz"
    try:
        ensure_private_dir(path, str(path))
    except PermissionError:
        # Fall back to home ~/.skyblitz if %LOCALAPPDATA%\SkyBlitz has an unexpected ACL.
        fallback = Path.home() / ".skyblitz"
        if fallback != path:
            ensure_private_dir(fallback, str(fallback))
            _migrate_legacy_data_dir(fallback)
            return fallback
        raise
    _migrate_legacy_data_dir(path)
    return path


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if sys.platform != "win32":
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


# --------------------------------------------------------------- Settings

@dataclass
class GuiSettings:
    provider: str = "gemini"
    model: str = "gemini-3.5-flash-lite"
    mode: str = "drive"
    host: str = "127.0.0.1"
    port: int = 8765
    live_enabled: bool = False
    overlay_enabled: bool = True
    exclude_from_capture: bool = True
    confirm_risky: bool = True
    turbo_mode: bool = False
    base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    stt_provider: str = "gemini:gemini-3.5-flash-lite"
    stt_language: str = "auto"
    speak_replies: bool = True
    auto_start_brain: bool = True
    hotkey_enabled: bool = True
    hotkey_combo: str = "Alt+Space"

    def normalized(self) -> "GuiSettings":
        mode = self.mode if self.mode in VALID_MODES else "drive"
        port = self.port if isinstance(self.port, int) and 1 <= self.port <= 65535 else 8765
        host = (self.host or "127.0.0.1").strip()
        return GuiSettings(
            provider=(self.provider or "gemini").strip().lower(),
            model=(self.model or "gemini-3.5-flash-lite").strip(),
            mode=mode,
            host=host,
            port=port,
            live_enabled=bool(self.live_enabled),
            overlay_enabled=bool(self.overlay_enabled),
            exclude_from_capture=bool(self.exclude_from_capture),
            confirm_risky=bool(self.confirm_risky),
            turbo_mode=bool(self.turbo_mode),
            base_url=(self.base_url or "").strip(),
            stt_provider=(self.stt_provider or "gemini:gemini-3.5-flash-lite").strip(),
            stt_language=(self.stt_language or "auto").strip(),
            speak_replies=bool(self.speak_replies),
            auto_start_brain=bool(self.auto_start_brain),
            hotkey_enabled=bool(self.hotkey_enabled),
            hotkey_combo=(self.hotkey_combo or "Alt+Space").strip(),
        )


def settings_path() -> Path:
    return gui_data_dir() / "gui_settings.json"


def load_settings() -> GuiSettings:
    data = _read_json_safe(settings_path())
    valid_fields = {f for f in GuiSettings.__dataclass_fields__}
    filtered = {k: v for k, v in data.items() if k in valid_fields}
    try:
        return GuiSettings(**filtered).normalized()
    except TypeError:
        return GuiSettings()


def save_settings(settings: GuiSettings) -> Path:
    path = settings_path()
    _atomic_write_json(path, asdict(settings.normalized()))
    return path


# --------------------------------------------------------------- History

@dataclass
class HistoryEntry:
    timestamp: float
    task: str
    mode: str
    status: str
    duration_s: float = 0.0
    summary: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def history_path() -> Path:
    return gui_data_dir() / "gui_history.json"


def _scrub_history_text(text: str, limit: int = 500) -> str:
    cleaned = redact(str(text or ""))
    return cleaned[:limit]


def load_history() -> list[HistoryEntry]:
    path = history_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    items: list[HistoryEntry] = []
    for row in raw[-HISTORY_LIMIT:]:
        if not isinstance(row, dict):
            continue
        try:
            items.append(
                HistoryEntry(
                    timestamp=float(row.get("timestamp", time.time())),
                    task=str(row.get("task", ""))[:500],
                    mode=str(row.get("mode", "dry-run")),
                    status=str(row.get("status", "done")),
                    duration_s=float(row.get("duration_s", 0.0)),
                    summary=str(row.get("summary", ""))[:500],
                )
            )
        except (TypeError, ValueError):
            continue
    return items


def append_history(entry: HistoryEntry) -> list[HistoryEntry]:
    items = load_history()
    safe_entry = HistoryEntry(
        timestamp=float(entry.timestamp or time.time()),
        task=_scrub_history_text(entry.task, 500),
        mode=entry.mode if entry.mode in VALID_MODES else "dry-run",
        status=str(entry.status or "done")[:32],
        duration_s=max(0.0, float(entry.duration_s or 0.0)),
        summary=_scrub_history_text(entry.summary, 500),
    )
    items.append(safe_entry)
    items = items[-HISTORY_LIMIT:]
    payload = [
        {
            "timestamp": i.timestamp,
            "task": i.task,
            "mode": i.mode,
            "status": i.status,
            "duration_s": round(i.duration_s, 2),
            "summary": i.summary,
        }
        for i in items
    ]
    _atomic_write_json(history_path(), payload)
    return items


def clear_history() -> None:
    _atomic_write_json(history_path(), [])


# --------------------------------------------------------------- Windows DPAPI keys

def _dpapi_available() -> bool:
    return sys.platform == "win32"


def _dpapi_protect(plaintext: bytes, entropy: bytes = b"FreefallGUI-DPAPI-v1") -> bytes:
    if sys.platform != "win32":
        raise KeyStorageError("Windows DPAPI is only available on Windows; API keys will not be saved in plaintext.")
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    in_buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    in_blob = DATA_BLOB(len(plaintext), in_buf)
    ent_buf = ctypes.create_string_buffer(entropy, len(entropy))
    ent_blob = DATA_BLOB(len(entropy), ent_buf)
    out_blob = DATA_BLOB()

    CRYPTPROTECT_UI_FORBIDDEN = 0x1
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "Freefall API Key",
        ctypes.byref(ent_blob),
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise KeyStorageError(f"DPAPI CryptProtectData failed: {ctypes.WinError(ctypes.get_last_error())}")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(ciphertext: bytes, entropy: bytes = b"FreefallGUI-DPAPI-v1") -> bytes:
    if sys.platform != "win32":
        raise KeyStorageError("Windows DPAPI is only available on Windows.")
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    in_buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    in_blob = DATA_BLOB(len(ciphertext), in_buf)
    ent_buf = ctypes.create_string_buffer(entropy, len(entropy))
    ent_blob = DATA_BLOB(len(entropy), ent_buf)
    out_blob = DATA_BLOB()

    CRYPTPROTECT_UI_FORBIDDEN = 0x1
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        ctypes.byref(ent_blob),
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise KeyStorageError(f"DPAPI CryptUnprotectData failed: {ctypes.WinError(ctypes.get_last_error())}")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


class KeyStore:
    """Stores API keys encrypted with Windows DPAPI in ``gui_keys.dpapi.json``."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or (gui_data_dir() / "gui_keys.dpapi.json")

    @property
    def path(self) -> Path:
        return self._path

    @property
    def supported(self) -> bool:
        return _dpapi_available()

    def _read_map(self) -> dict[str, str]:
        data = _read_json_safe(self._path)
        entries = data.get("keys", {})
        if not isinstance(entries, dict):
            return {}
        return {str(k): str(v) for k, v in entries.items() if isinstance(k, str) and isinstance(v, str)}

    def _write_map(self, entries: dict[str, str]) -> None:
        payload = {"version": 1, "scheme": "win32-dpapi", "keys": entries}
        _atomic_write_json(self._path, payload)

    def has_key(self, env_name: str) -> bool:
        return bool(env_name and env_name in self._read_map())

    def stored_env_names(self) -> list[str]:
        return sorted(self._read_map().keys())

    def set_key(self, env_name: str, value: str) -> None:
        name = (env_name or "").strip()
        secret = (value or "").strip()
        if not name:
            raise ValueError("env_name cannot be empty")
        entries = self._read_map()
        if not secret:
            entries.pop(name, None)
            self._write_map(entries)
            return
        encrypted = _dpapi_protect(secret.encode("utf-8"))
        entries[name] = base64.b64encode(encrypted).decode("ascii")
        self._write_map(entries)

    def delete_key(self, env_name: str) -> None:
        entries = self._read_map()
        if env_name in entries:
            entries.pop(env_name)
            self._write_map(entries)

    def get_key(self, env_name: str) -> str | None:
        entries = self._read_map()
        blob_b64 = entries.get(env_name)
        if not blob_b64:
            return None
        try:
            raw = base64.b64decode(blob_b64.encode("ascii"))
            return _dpapi_unprotect(raw).decode("utf-8")
        except (ValueError, KeyStorageError):
            return None

    def load_all(self) -> dict[str, str]:
        """Decrypt all stored keys into a fresh ``{ENV_NAME: secret}`` dict.
        Callers should pass these solely to the child brain process env."""
        out: dict[str, str] = {}
        for name, blob_b64 in self._read_map().items():
            try:
                raw = base64.b64decode(blob_b64.encode("ascii"))
                val = _dpapi_unprotect(raw).decode("utf-8")
                if val:
                    out[name] = val
            except (ValueError, KeyStorageError):
                continue
        return out
