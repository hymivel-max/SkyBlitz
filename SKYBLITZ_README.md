<div align="center">

<img src="assets/skyblitz-logo.png" alt="SkyBlitz Logo" width="460" />

# ⚡ SkyBlitz

### **Ultra-Fast AI Voice, Vision & Desktop Automation Agent**

*Vibe-coded by **Adwaith** — a 16-year-old Plus One student from **Kollam, Kerala, India** 🇮🇳*  
*Built on top of the open-source [Freefall](https://github.com/walidboulanouar/freefall) core and upgraded into a full Windows-first, 60 FPS animated desktop AI companion with `<30 ms` instant local execution, two-way Gemini Live voice, hardware-composited screen overlays, and universal third-party API support.*

<p>
  <img src="https://img.shields.io/badge/Developer-Adwaith%20(16%2C%20Kollam%20%F0%9F%87%AE%F0%9F%87%B3)-FF6233?style=for-the-badge" alt="Developer: Adwaith" />
  <img src="https://img.shields.io/badge/Windows-10%20%2F%2011%20(x64)-0078D4?style=for-the-badge&logo=windows" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/Python-3.11%20%E2%80%93%203.15-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.11-3.15" />
  <img src="https://img.shields.io/badge/UI-PySide6%20Qt%206.12%20(60%20FPS)-41CD52?style=for-the-badge&logo=qt&logoColor=white" alt="PySide6 60 FPS" />
  <img src="https://img.shields.io/badge/Security-Windows%20DPAPI%20%2B%20SafetyGate-1FA971?style=for-the-badge" alt="Security" />
  <img src="https://img.shields.io/badge/License-MIT-A4ACBD?style=for-the-badge" alt="MIT License" />
</p>

<p>
  <a href="#-about-the-creator">Creator</a> •
  <a href="#-visual-showcase">Screenshots</a> •
  <a href="#-languages--tech-stack">Languages & Stack</a> •
  <a href="#-capabilities--features">Capabilities</a> •
  <a href="#-response-rate--latency-benchmarks">Response Rate</a> •
  <a href="#-third-party-api--model-connection-guide">Third-Party APIs</a> •
  <a href="#-installation--setup-guide">Installation</a> •
  <a href="#-architecture">Architecture</a> •
  <a href="#-security--privacy">Security</a>
</p>

</div>

---

## 👨‍💻 About the Creator

> **"Talk, type, batch, or fly — SkyBlitz acts at the speed of thought."**

Hi! I'm **Adwaith**, a **16-year-old Plus One (`Class 11`) student** from **Kollam, Kerala, India**.  
I **vibe-coded** **SkyBlitz** to transform a macOS-centric computer-use agent into an ultra-responsive, full-featured Windows desktop AI powerhouse — adding a custom **60 FPS animated Qt6 UI**, a **translucent click-through Windows overlay**, **`<30 ms` instant local actions**, **real-time two-way Gemini voice**, **`⚡ Turbo` automation**, **multi-task batching**, and **plug-and-play third-party API support**.

This repository contains the **complete open-source codebase** ready to clone, inspect, customize, and run straight from source — no pre-compiled binary blobs required.

---

## 📸 Visual Showcase

<div align="center">

### **SkyBlitz 60 FPS Dark-Glassmorphic Desktop Workspace**
<img src="assets/skyblitz-ui-hero.png" alt="SkyBlitz Main Window — 60 FPS Animated Qt6 UI with Multi-Task Queue, Turbo Mode, and Live Voice" width="760" />

<br/><br/>

<table>
  <tr>
    <td align="center" width="58%">
      <b>⚙️ Universal Provider &amp; Key Vault Settings</b><br/><br/>
      <img src="assets/skyblitz-settings.png" alt="SkyBlitz Settings — Provider Selection, Custom Base URL, Live Test Connection, and Windows DPAPI Vault" width="460" />
    </td>
    <td align="center" width="42%">
      <b>🪟 Floating Click-Through Overlay Pill</b><br/><br/>
      <img src="assets/skyblitz-overlay-pill.png" alt="SkyBlitz Floating Frosted Status Pill" width="320" />
      <br/><br/>
      <b>🎯 Companion Motion &amp; Screen Control</b><br/><br/>
      <img src="assets/freefall-hook-talk-small.gif" alt="Live Voice and Screen Control Animation" width="320" />
    </td>
  </tr>
  <tr>
    <td align="center">
      <b>🎛️ Execution Modes Overview</b><br/><br/>
      <img src="assets/freefall-feature-modes.png" alt="Dry-run, Background, Drive, and Guide Modes" width="420" />
    </td>
    <td align="center">
      <b>⚡ How the Streaming Loop Works</b><br/><br/>
      <img src="assets/freefall-feature-how-it-works.png" alt="How Screen and Voice Streaming Works" width="420" />
    </td>
  </tr>
</table>

</div>

---

## 🛠️ Languages & Tech Stack

SkyBlitz spans a multi-language desktop + brain architecture across `src/`, `app/`, `clients/`, `packaging/`, `protocol/`, and `scripts/`:

| Language | Scope in Repository | Verified Codebase Size | Primary Role |
| :--- | :--- | :---: | :--- |
| **Python** | `src/freefall/`, `scripts/` | **186 files · 78,608 lines** | Core AI brain server, WebSocket/MCP middleware, safety gate, `<30 ms` fast-actions engine, 60 FPS PySide6 Qt6 GUI, Win32 `ctypes` overlay & `SendInput` executor, audio & voice I/O |
| **Swift** | `app/` | **253 files · 51,468 lines** | Upstream macOS native client (`FreefallCore`, `FreefallClient`, `FreefallApp`) |
| **Rust** | `clients/` | **95 files · 45,347 lines** | Cross-platform native client crates (`clients/windows/`) |
| **Shell (`sh`)** | `scripts/`, `clients/` | **21 files · 1,597 lines** | CI, macOS/Linux build & tooling scripts |
| **JSON / TOML** | `protocol/`, `src/`, `pyproject.toml` | **22 files · 5,465 lines** | Protocol v1 schema, model catalogs, project config & pins |
| **PowerShell & WiX** | `clients/windows/packaging/` | **3 files · 566 lines** | Windows MSI installer & verification scripts |
| **Windows Batch (`.bat`/`.cmd`)** | Desktop launcher & packaging | **3 files · 123 lines** | One-click Windows launcher scripts (`SkyBlitz.bat`) |

### Core Python Runtime Stack
- **GUI & 60 FPS Rendering:** `PySide6-Essentials` (`Qt 6.12`, `QPainter`, `QPropertyAnimation`, `QSystemTrayIcon`) + automatic zero-dependency `tkinter` fallback
- **Win32 System Integration (`ctypes` + `pywin32`):** Per-monitor DPI (`PerMonitorV2`), `SendInput`, `WH_KEYBOARD_LL`/`WH_MOUSE_LL`, `WM_CLOSE`, `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`, `DwmGetWindowAttribute`, `CryptProtectData` (DPAPI), UI Automation (`comtypes` / Win32 fallback)
- **Networking & Streaming:** `asyncio`, `websockets`, `httpx` (origin-pooled keep-alive), `uvicorn`, `starlette`, `mcp`
- **Vision & Audio:** `mss`, `Pillow`, `sounddevice` (PortAudio 24 kHz PCM16), `numpy`, Windows `SAPI.SpVoice` TTS

---

## 🎯 Capabilities & Features

### 1. ⚡ `<30 ms` Local Instant Engine (`fast_actions.py`)
Simple desktop requests never wait 5–10 seconds for a cloud vision planner. SkyBlitz intercepts and executes them locally in **under 30 milliseconds** — whether you **type** them or **speak** them in Live mode:
- **Open Apps:** `Open Notepad`, `Open Brave`, `Open Chrome`, `Open Edge`, `Open Firefox`, `Open VS Code`, `Open Calculator`, `Open Paint`, `Open Task Manager`, `Open Settings`, `Open PowerShell`, `Open CMD`, `Open Terminal`, `Open Spotify`, `Open uTorrent`, `Open File Explorer`
- **Gracefully Close Apps (`WM_CLOSE`):** `Close Notepad`, `Close all PowerShell`, `Close Brave`, `Close Chrome`, `Close Edge`, `Close uTorrent`, `Close Terminal` *(critical Windows system & Python processes are strictly protected and refused)*
- **Instant Compound Web & Searches:** `Open YouTube`, `Open YouTube and search lo-fi music`, `Play synthwave on YouTube`, `Open Google and search Python 3.15`, `Open Gmail`, `Open GitHub`, `Open ChatGPT`, `Open Claude`, `Open WhatsApp`, `Open Reddit`, `Open LinkedIn`, `Open Wikipedia`, or any valid `https://` URL / domain
- **Folders & Paths:** `Open Downloads`, `Open Documents`, `Open Desktop`, `Open Pictures`, `Open Music`, `Open Videos`, `Open C:\Users\...` *(executables & UNC shares blocked)*
- **Window, Tab & Media Hotkeys:** `Minimize`, `Maximize`, `Show desktop`, `Switch window`, `New tab`, `Close tab`, `Next tab`, `Previous tab`, `Reopen tab`, `Refresh`, `Copy`, `Paste`, `Undo`, `Redo`, `Save`, `Select all`, `Volume up`, `Volume down`, `Mute`, `Play pause`, `Next track`, `Previous track`

### 2. 🖱️ Full Vision + UIA Screen Automation (`Drive` Mode)
For complex, multi-step visual tasks (*"Reply to this email"*, *"Fill out this form"*, *"Click the blue Export button"*), SkyBlitz captures your screen (`mss`), inspects Windows UI controls (`act/ax.py`), plans actions with your chosen multimodal LLM, and injects physical-pixel-accurate `SendInput` events (`click`, `double`, `move`, `drag`, `scroll`, `type`, `press`, `hold`, `release`, `open`, `wait`) with `OUR_TAG` event isolation.

### 3. 🎙️ Two-Way Real Voice + Live Animated Equalizer
- **Gemini Live Two-Way Audio (`● Live: ON` + `🔊 Voice: ON`):** Streams `24 kHz` mono PCM16 audio in `20 ms` chunks and plays Gemini's natural human voice back gaplessly via `OptionalSpeakerPlayer`, with **instant barge-in flush** when you interrupt and a **60 FPS 14-bar voice waveform** reacting in real time.
- **Push-to-Talk + Windows TTS (`● Live: OFF` + `🔊 Voice: ON`):** Transcribes mic input via Gemini (`gemini:gemini-3.5-flash-lite`) or your configured STT and speaks text responses aloud using non-blocking Windows `SAPI.SpVoice`.

### 4. 🪟 60 FPS Hardware-Composited Windows Overlay (`qt_overlay.py`)
- **Click-Through Canvas (`WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_NOACTIVATE`):** Draws glowing rounded target boxes, arrows, circles, step badges, expanding click ripples, Bezier Drop cursor trails, and floating captions without ever stealing focus from your active app.
- **Interactive Frosted Status Pill:** Draggable capsule with live timer, animated mic bars, `Stop` button, and a **1.0s settle-gated Confirmation Card** (`Approve` / `Cancel`).
- **Capture-Invisible (`WDA_EXCLUDEFROMCAPTURE`):** Automatically hides SkyBlitz's own windows and overlays from screenshots sent to the model.

### 5. 🔀 Multi-Task Batch Queue & `⚡ Turbo` Mode
- **Multi-Command Batching:** Send multiple lines (`Shift+Enter`) or `;`-separated commands in one message (`open notepad; open brave; open youtube and search lo-fi`). Instant commands run concurrently across a 4-thread pool while LLM tasks queue FIFO and auto-advance on completion.
- **`⚡ Turbo: ON` Mode:** Auto-approves routine UI confirmations in `<1 ms` so multi-step workflows run without popup pauses, while keeping `SafetyGate` `DENY` rules active against dangerous commands.

### 6. 🌐 Global Hotkey & System Tray
- Press **`Alt+Space`** (or `Ctrl+Shift+Space`) from any app to toggle SkyBlitz, automatically saving your active foreground window handle so `Drive` commands target the right app.
- Minimize to the **Windows System Tray** with quick toggles for Overlay, Turbo, Settings, and Quit.

---

## ⚡ Response Rate & Latency Benchmarks

Measured directly on Windows (x64, `1920x1080`, Python `3.15.3`) during live optimization and testing:

| Operation / Stage | Latency / Rate | How SkyBlitz Achieves It |
| :--- | :---: | :--- |
| **Local Instant Actions (`fast_actions.py`)** | **`< 30 ms`** | Direct Win32 `WM_CLOSE`, `SendInput`, `os.startfile`, and URL dispatch bypassing LLM inference completely |
| **Fast-Path Miss / Router Overhead** | **`~ 0.01 ms`** | Pure pre-compiled regex & allowlist lookup before touching network/async queue |
| **Turbo Auto-Approval (`confirm.request`)** | **`< 1 ms`** | Immediate client-side reply when `⚡ Turbo` is active |
| **UI & Overlay Animation Loop** | **`16 ms` (`60 FPS`)** | Adaptive Qt6 `QTimer` (`16 ms` active / `120 ms` idle) + `16 ms` GUI event poll |
| **Mic Audio Chunking** | **`20 ms`** | `480`-sample `24 kHz` PCM16 `RawInputStream` frames (down from `100 ms`) |
| **Live End-of-Speech VAD** | **`200 ms`** | Fast `live_silence_ms` cutoff before model starts answering |
| **Screen Capture Frame Prep** | **`~50%` smaller** | `1024px` max edge `BILINEAR` downscale + JPEG `65` + cached `Frame.b64()` |
| **Gemini `gemini-3.5-flash-lite` (Minimal Thinking)** | **`562 ms`** *(benchmarked)* | Default SkyBlitz model + startup HTTPS origin pre-warming + cached fallback flags |
| **Gemini `gemini-3.1-flash-lite`** | **`638–870 ms`** *(benchmarked)* | Fast low-latency alternative |
| **Gemini `gemini-2.5-flash`** | **`1,058 ms`** *(benchmarked)* | Balanced vision + reasoning |
| **Gemini `gemini-3-flash-preview`** | **`1,596 ms`** *(benchmarked)* | Higher reasoning tasks |

> *Note: Cloud API latencies vary by region, network conditions, and provider load, while local routing, UI rendering, audio chunking, and middleware overhead remain consistently sub-30 ms.*

---

## 🌐 Third-Party API & Model Connection Guide

SkyBlitz works with **cloud APIs**, **unified gateways**, **custom proxy endpoints**, and **100% local models** — switch anytime inside **Settings → Provider & Keys** and verify with **`Test Connection`** before restarting the brain.

### Step-by-Step in the SkyBlitz GUI
1. Click **Settings** (top-right) → **Provider & Keys**.
2. Choose a **Model Provider** and pick/type a **Model** name.
3. *(Optional)* Enter a custom **Base URL** if using a third-party gateway, regional proxy, or local server.
4. Paste your **API Key** (encrypted immediately with **Windows DPAPI** — never stored in plaintext).
5. Click **Test Connection** to verify reachability and measure round-trip `ms`.
6. Click **Save & Restart Brain**.

---

### Supported Providers & Configuration Reference

| Provider | GUI Name | Model Example | Default / Custom `base_url` | Key Env Variable |
| :--- | :--- | :--- | :--- | :--- |
| **Google Gemini** | `Gemini` | `gemini-3.5-flash-lite` *(default)* | `https://generativelanguage.googleapis.com/v1beta` | `GEMINI_API_KEY` |
| **OpenAI** | `OpenAI` | `gpt-4.1-mini` / `gpt-4o-mini` | `https://api.openai.com/v1` | `OPENAI_API_KEY` |
| **Anthropic (Claude)** | `Anthropic` | `claude-haiku-4-5` / `claude-sonnet-4-5` | `https://api.anthropic.com/v1` | `ANTHROPIC_API_KEY` |
| **OpenRouter** | `OpenRouter` | `anthropic/claude-haiku-5.5` | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` |
| **DeepSeek** | `DeepSeek` | `deepseek-flash` / `deepseek-chat` | `https://api.deepseek.com` | `DEEPSEEK_API_KEY` |
| **Groq** | `Groq (OpenAI-compat)` | `meta-llama/llama-4-scout-17b-16e-instruct` | `https://api.groq.com/openai/v1` | `OPENAI_COMPATIBLE_API_KEY` |
| **Ollama (Local)** | `Ollama (Local)` | `qwen2.5vl:7b` / `gemma3:12b` | `http://localhost:11434/v1` | *(not required)* |
| **LM Studio (Local)** | `LM Studio (Local)` | `local-model` | `http://localhost:1234/v1` | *(not required)* |
| **vLLM (Local)** | `vLLM (Local)` | Served model name | `http://localhost:8000/v1` | *(not required)* |
| **Any OpenAI-Compatible API** | `Custom OpenAI-compatible` | `vendor/model-name` | `https://your-gateway.example.com/v1` | `OPENAI_COMPATIBLE_API_KEY` |
| **Offline Demo** | `Demo (Offline scripted)` | `demo` | *(offline)* | *(not required)* |

### Connecting Any Third-Party `base_url` (Together, Fireworks, LiteLLM, Azure-Proxy, Custom APIs)

1. In **Settings → Provider & Keys**, select **`Custom OpenAI-compatible`**.
2. Set **Base URL** to your provider's `/v1` root (trailing slashes are normalized automatically):
   - **Together AI:** `https://api.together.xyz/v1`
   - **Fireworks AI:** `https://api.fireworks.ai/inference/v1`
   - **LiteLLM / OneAPI / Local Proxy:** `http://127.0.0.1:4000/v1` *(loopback `http://` is allowed; remote servers require `https://`)*
3. Enter the exact **Model** ID expected by that endpoint and paste your API key.
4. Click **Test Connection** → **Save & Restart Brain**.

Or configure third-party endpoints via environment variables / CLI:
```powershell
$env:OPENAI_COMPATIBLE_API_KEY = "sk-your-key"
$env:FREEFALL_OPENAI_COMPATIBLE_BASE_URL = "https://api.together.xyz/v1"
$env:PYTHONPATH = "src"
python -m freefall run --provider openai-compatible:meta-llama/Llama-Vision-Free --text "open calculator"
```

> **Note:** Setting custom `https://` endpoints works out of the box. Remote unencrypted `http://` URLs are blocked by default for security (loopback `127.0.0.1` / `localhost` / `[::1]` `http://` is always allowed for local Ollama/LM Studio/vLLM).

---

## 📦 Installation & Setup Guide

### 1. Clone or Download the Repository
```powershell
git clone https://github.com/walidboulanouar/freefall.git
cd FreeFall
```
*(Or download and extract the full SkyBlitz project folder.)*

### 2. Install Python Dependencies (Windows)
Requires **Python 3.11+** (recommended **3.12–3.15**):

```powershell
# Optional: create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install all GUI, Windows capture, audio, and backend packages
pip install PySide6-Essentials pillow mss pywin32 sounddevice httpx websockets numpy pydantic pydantic-settings anyio click python-dotenv certifi
```

*(For full CLI / MCP / signed-update / test tooling, install editable with extras: `pip install -e ".[voice,dev]"` plus `PySide6-Essentials`.)*

### 3. Verify Your Environment
```powershell
$env:PYTHONPATH = "src"
python -m freefall doctor
```
You should see `Screen capture: ok`, `Microphone: ok`, and your display resolution (`1920x1080 @1x`).

### 4. Launch SkyBlitz
```powershell
$env:PYTHONPATH = "src"
python -m freefall.gui
```
Or create a one-click `SkyBlitz.bat` in the project root:
```bat
@echo off
cd /d "%~dp0"
set "PYTHONPATH=src"
python -m freefall.gui
if errorlevel 1 pause
```

### 5. Useful CLI Commands
```powershell
$env:PYTHONPATH = "src"

python -m freefall --help                                   # Show all subcommands
python -m freefall doctor                                   # Check permissions, capture, mic, keys & displays
python -m freefall serve --port 8765 --app-provider gemini:gemini-3.5-flash-lite  # Run brain server only
python -m freefall run --provider fake:demo --text "hi"     # Quick CLI test
```

### Optional: Building a Standalone `.EXE` Yourself
If you ever want to package SkyBlitz into a Python-free Windows bundle (`dist/SkyBlitz/SkyBlitz.exe`):
```powershell
pip install pyinstaller
python -m PyInstaller --noconfirm --clean packaging\windows\SkyBlitz.spec
```

---

## 🏗️ Architecture

```mermaid
flowchart TB
    subgraph Client["🖥️ SkyBlitz Windows Client (src/freefall/gui/ & overlay/)"]
        UI["60 FPS PySide6 Qt6 UI\n(qt_app.py · qt_widgets.py)"]
        Fast["⚡ Fast Actions (<30 ms)\n(fast_actions.py)"]
        Overlay["🪟 Click-Through Overlay\n(qt_overlay.py · WS_EX_TRANSPARENT)"]
        Audio["🎙️ 20ms Mic & 🔊 24kHz Speaker + TTS\n(ws_client.py · voice_out.py)"]
    end

    subgraph IPC["🔌 Authenticated Loopback WebSocket (/v1/session)"]
        Proto["JSON Envelopes + >BdI Binary MediaFrames\nHMAC-SHA256 Owner Auth"]
    end

    subgraph Brain["🧠 Freefall Brain Server (src/freefall/)"]
        Srv["Session Manager & Task Store (SQLite WAL)\n(server/ · tasks/)"]
        Gate["🛡️ SafetyGate & Secret Redactor\n(safety/ · redact.py)"]
        Prov["🌐 Origin-Pooled Providers\n(Gemini · OpenAI · Claude · OpenRouter · Custom URL)"]
    end

    subgraph Win32["⚙️ Native Windows Layer"]
        Act["SendInput · WM_CLOSE · UIA/Win32 AX · mss Capture\n(act/windows.py · act/ax.py · capture/)"]
        Vault["🔐 Windows DPAPI KeyStore & NTFS ACLs\n(storage.py · private_dir.py · winacl.py)"]
    end

    UI -->|Instant match| Fast --> Act
    UI <--> Overlay
    UI <--> Audio
    UI <--> Proto <--> Srv
    Srv <--> Gate
    Srv <--> Prov
    Proto -->|Drive / Background| Act
    UI --> Vault
```

### Key Modules Added & Upgraded for SkyBlitz

| Path | Responsibility |
| :--- | :--- |
| [src/freefall/gui/qt_app.py](src/freefall/gui/qt_app.py) | 60 FPS animated Qt6 main window, system tray, multi-task queue, batching, `⚡ Turbo`, `🔊 Voice`, `● Live`, and `QtSettingsDialog` |
| [src/freefall/gui/qt_widgets.py](src/freefall/gui/qt_widgets.py) | Glassmorphic Qt stylesheet, `AnimatedDropWidget`, 14-bar `VoiceWaveformWidget`, `StatusPillWidget`, Win32 dark titlebar & SkyBlitz icons |
| [src/freefall/gui/qt_overlay.py](src/freefall/gui/qt_overlay.py) | 60 FPS hardware-composited translucent click-through ink canvas, ripples, Bezier cursor trail, and draggable pill |
| [src/freefall/gui/fast_actions.py](src/freefall/gui/fast_actions.py) | `<30 ms` local Windows app/site/search/close/folder/hotkey/chain engine with protected-process safety |
| [src/freefall/gui/voice_out.py](src/freefall/gui/voice_out.py) | Gapless `24 kHz` PCM16 `OptionalSpeakerPlayer` (with barge-in flush) + non-blocking `WindowsTTS` (`SAPI.SpVoice`) |
| [src/freefall/gui/ws_client.py](src/freefall/gui/ws_client.py) | Background `/v1/session` WebSocket client, `>BdI` `MediaFrame` codec, `20 ms` mic capture, `1024px` screen capture, and `WindowsBackend` execution |
| [src/freefall/gui/storage.py](src/freefall/gui/storage.py) | `%LOCALAPPDATA%\Freefall` settings/history + Windows DPAPI encrypted `KeyStore` + live `test_provider_connection` |
| [src/freefall/gui/brain_process.py](src/freefall/gui/brain_process.py) | Child `freefall serve` lifecycle (`CREATE_NO_WINDOW`, `stdin=PIPE` exit-with-app, port probe `+1..+10`, custom base URL forwarding) |
| [src/freefall/act/ax.py](src/freefall/act/ax.py) | Cross-platform accessibility: macOS `ApplicationServices` + Windows UIA (`comtypes`) / pure `ctypes` Win32 fallback |
| [src/freefall/overlay/](src/freefall/overlay/__init__.py) | Reusable Win32 DPI (`PerMonitorV2`), `WDA_EXCLUDEFROMCAPTURE`, `DWMWA_EXTENDED_FRAME_BOUNDS`, and Tkinter overlay fallback |

---

## 🛡️ Security & Privacy

- **Windows DPAPI Encryption:** API keys are encrypted per-user using `CryptProtectData` (`crypt32.dll`) into `%LOCALAPPDATA%\Freefall\gui_keys.dpapi.json` and passed exclusively via child process environment variables (`FREEFALL_APP_KEYS`). Keys are scrubbed from logs and diagnostics via `redact.py`.
- **Mutual HMAC-SHA256 Handshake:** Local WebSocket sessions authenticate both client and brain with `owner_nonce` / `owner_proof`; invalid `FREEFALL_OWNER_TOKEN` values fail closed.
- **Owner-Private NTFS ACLs:** Data directories (`%LOCALAPPDATA%\Freefall`, `~/.freefall`) restrict access strictly to your Windows user, `SYSTEM`, and `Administrators`.
- **Capture Exclusion (`WDA_EXCLUDEFROMCAPTURE`):** Keeps SkyBlitz windows and overlays invisible in frames sent to vision models.
- **Hard Safety Guardrails:** `SafetyGate` `DENY` rules, `open_links.py` dangerous-extension/UNC blocking, `1.0s` overlay confirm settle timers, `Esc Esc` emergency abort, and protected-process close refusals stay active at all times—even in `⚡ Turbo` mode.

---

## 🤝 Credits & License

- **Created & Vibe-Coded by:** **Adwaith** *(16 years old, Class 11 / Plus One, Kollam, Kerala, India)*
- **Core Engine Attribution:** Built upon [Freefall](https://github.com/walidboulanouar/freefall)
- **License:** [MIT License](LICENSE)

<div align="center">
  <br/>
  <b>⚡ Built with passion in Kollam, Kerala — Star the repo if SkyBlitz helps you move faster on Windows!</b>
</div>
