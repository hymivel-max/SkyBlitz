<div align="center">

<img src="assets/skyblitz-logo.png" alt="SkyBlitz™ Official Logo" width="260" />

# ⚡ SkyBlitz™ — Version 1.0.1.1 Release Notes

### **Patch & Architecture Release · Unified Qt6 Hub, Multi-Language Core & Production Windows Packaging**

*Directed by **Adwaid** & **Pacha International** · Kollam, Kerala, India*  
*An **Antigravity** Human–AI Engineering Project built with **Antigravity**, **Claude**, and **Gemini***

<p>
  <img src="https://img.shields.io/badge/Release-v1.0.1.1%20Patch-FF6233?style=for-the-badge" alt="Release v1.0.1.1" />
  <img src="https://img.shields.io/badge/Windows%2010%2F11-x64%20Available-0078D4?style=for-the-badge" alt="Windows 10/11 x64" />
  <img src="https://img.shields.io/badge/Linux-X11%20%2F%20Wayland-1FA971?style=for-the-badge" alt="Linux Available" />
  <img src="https://img.shields.io/badge/Core-Rust%20%7C%20Python%20%7C%20Swift-5E9BFF?style=for-the-badge" alt="Rust Python Swift Core" />
  <img src="https://img.shields.io/badge/Vault-Windows%20DPAPI-8B5CF6?style=for-the-badge" alt="Windows DPAPI Vault" />
  <img src="https://img.shields.io/badge/Purpose-Educational%20%26%20Research-F2A600?style=for-the-badge" alt="Educational Purpose" />
</p>

<p>
  <a href="#-whats-fixed--upgraded-in-v1011">What's New &amp; Fixed</a> •
  <a href="#-features--architecture-highlights">Highlights</a> •
  <a href="#-visual-showcase">Visual Showcase</a> •
  <a href="#-multi-language-architecture">Multi-Language Stack</a> •
  <a href="#-quick-launch-installer--cli">Quick Launch &amp; CLI</a> •
  <a href="#-platform-availability--roadmap">Platforms</a> •
  <a href="#-vision--core-philosophy">Vision &amp; License</a>
</p>

</div>

---

## 🚀 What's Fixed & Upgraded in `v1.0.1.1`

**SkyBlitz™ `v1.0.1.1`** is a comprehensive stability, packaging, UI, and multi-language upgrade release focused on friction-free Windows deployment, zero-latency desktop control, and local-first security:

- **Live Mode & SSL `[Errno 2]` Resolution:** Fixed missing certificate path errors (`FileNotFoundError: [Errno 2]`) when activating Live voice/vision mode in frozen builds by bundling `certifi/cacert.pem` cleanly alongside an automatic OS certificate store fallback across `gemini_live.py`, `openai_realtime.py`, `interactions.py`, and `openai.py`.
- **Clean Standalone Windows `.EXE` & Setup Wizard:** Fixed missing `pywin32` (`win32api.pyd`, `pywintypes`, `pythoncom`, `win32con`, `win32gui`) runtime imports inside frozen builds and wrapped the verified release into `SkyBlitz-Setup.exe` (`packaging/windows/installer_wizard.py`, `SkyBlitz.iss`).
- **AppData Path Migration (`%LOCALAPPDATA%\SkyBlitz`):** Automatically migrates existing settings, logs, and custom skills from legacy `Freefall` folders to clean `SkyBlitz` storage paths (`storage.py`, `skill_loader.py`).
- **Full Application Shutdown from Overlay:** Added direct close (`✕`) and right-click **`✖ End (Exit SkyBlitz)`** actions on the floating overlay pill (`qt_overlay.py` → `QtFreefallApp.end_application()`) to tear down the overlay, background brain, tray icon, and main window cleanly without leaving orphaned processes.
- **Obsidian Midnight-Glass UI & Transparent Emblem:** Replaced legacy styling with a refined 60 FPS PySide6 dark-glass interface featuring a clean borderless logo (`assets/skyblitz-logo.png`), simplified Control Deck (`Dry-run | Background | Drive | Guide` · `⚡ Turbo` · `● Live` · `More ▾`), and integrated **`🧩 Skills`** tab.

---

## ✨ Features & Architecture Highlights

| Capability | Summary | Core Modules |
| :--- | :--- | :--- |
| **Multi-Language Core Engine** | Combines **Rust**, **Python**, **Swift**, **Shell**, **PowerShell**, and **Batch** so performance-critical native automation never relies on Python alone. | `clients/`, `src/skyblitz/`, `src/freefall/`, `app/Sources/` |
| **Unified Qt6 AI Voice & Vision Hub** | Sleek 60 FPS Obsidian Midnight-Glass desktop workspace with queue tracking, live voice controls, collapsible secondary drawer, and instant diagnostics. | `qt_app.py`, `qt_widgets.py`, `qt_overlay.py` |
| **Zero-Latency DPI-Aware Cursor & Overlay** | System DPI normalization (`GetDpiForSystem` / `96 DPI` baseline), tuned `42 ms` smooth glide & `15 ms` double-click timing, drift sync, and click-through capture-excluded overlay (`WDA_EXCLUDEFROMCAPTURE`). | `skyblitz_cursor.py`, `cursor_accel.rs`, `CursorEngine.swift` |
| **Smart Windows UIA Task & Window Control** | Responds to `ax.query` via Win32 UI Automation (`ControlViewWalker`), `EnumChildWindows`, and popup/dialog layering (`#32768`, `#32770`, `WS_POPUP`) alongside **BG Manager & Silent End Task**. | `ws_client.py`, `non_display_manager.py`, `process_reaper.py`, `silent_reaper.rs` |
| **Custom Skill & Streaming Folder Analyzer** | Manage multiple `skill.md` instruction files (`128 KB` limit, sanitized slugs) alongside constant-memory scanning of `20,000–1,000,000+` line repositories with `SafetyGate` action guards. | `skill_loader.py`, `folder_analyzer.py`, `skills.rs`, `folder_scan.rs`, `safety/gate.py` |
| **Local Credential Security (DPAPI Vault)** | Encrypts API keys per Windows user via `CryptProtectData` (`gui_keys.dpapi.json`), strips inherited env vars before brain launch, redacts secrets from logs, and authenticates local IPC over HMAC-SHA256. | `storage.py`, `brain_process.py`, `freefall/redact.py`, `ws_client.py` |

---

## 📸 Visual Showcase

<div align="center">

<img src="assets/skyblitz-ui-hero.png" alt="SkyBlitz Main Workspace — Obsidian Midnight-Glass UI, Simplified Control Deck, and Task Queue" width="760" />

<br /><br />

<table>
  <tr>
    <td align="center" width="55%">
      <strong>⚙️ Provider Settings &amp; Windows DPAPI Vault</strong><br /><br />
      <img src="assets/skyblitz-settings.png" alt="SkyBlitz Settings — Providers, Base URL, and Windows DPAPI Vault" width="430" />
    </td>
    <td align="center" width="45%">
      <strong>🪟 Dynamic Overlay Start / Stop Pill</strong><br /><br />
      <img src="assets/skyblitz-overlay-pill.png" alt="SkyBlitz Floating Click-Through Overlay Pill" width="320" />
    </td>
  </tr>
</table>

</div>

---

## 🛠️ Multi-Language Architecture

SkyBlitz™ pairs native OS modules with an ergonomic Python orchestration layer:

| Language | Scope | Key Native & Application Modules |
| :--- | :--- | :--- |
| **Rust** | `clients/core/`, `clients/windows/`, `clients/linux/`, `clients/brain/` | `cursor_accel.rs` (DPI scaling & pointer acceleration), `silent_reaper.rs` & `win/system_ops.rs` (Silent End Task & Win32 window state ops), `skills.rs`, `folder_scan.rs` (streaming analysis), `uia.rs`, `winlist.rs`, `safety.rs`, `privacy.rs` |
| **Python** | `src/skyblitz/`, `src/freefall/`, `packaging/` | Unified `skyblitz` CLI/GUI package, 60 FPS PySide6 workspace (`qt_app.py`), `ax.query` UIA/popup walker (`ws_client.py`), `skyblitz_cursor.py`, BG Manager (`non_display_manager.py`, `process_reaper.py`), `fast_actions.py`, `skill_loader.py`, `folder_analyzer.py`, `SafetyGate` |
| **Swift** | `app/Sources/FreefallCore/`, `FreefallClient/`, `FreefallApp/` | Native macOS upgrades including `CursorEngine.swift`, `BackgroundManager.swift`, `SkillLoader.swift`, `FolderAnalyzer.swift`, `Safety.swift`, and `PasswordManagers.swift` *(macOS build in progress)* |
| **Shell / PowerShell / Batch** | `SkyBlitz.sh`, `SkyBlitz.bat`, `clients/windows/packaging/` | Cross-platform launch wrappers, `.venv` bootstrapping, Windows installer cleanup (`Uninstall.bat`), and Inno Setup (`SkyBlitz.iss`) packaging |

---

## 🔍 Key Capabilities Breakdown

### 1. Windows UIA, Small Controls & Popup Dialog Precision
- **`ws_client.py` (`ax.query`):** Combines Windows UI Automation (`ControlViewWalker`) with Win32 `EnumChildWindows` fallback and top-level dialog/menu inspection (`#32768`, `#32770`, `WS_POPUP` tagged `layer=True`) so tiny toolbar icons, small hyperlinks (`>= 4x4 px`), scrollbars, and modal dialogs are reliably surfaced with `1280px` screen frames.

### 2. Zero-Latency DPI-Aware Cursor & OS Overlay
- **`skyblitz_cursor.py` & `cursor_accel.rs`:** Reads real OS DPI (`GetDpiForSystem`), accelerates cursor paths (`42 ms` smooth glide, `15 ms` double-click interval), and reconciles live pointer position against OS drift (`_last_os_pos`).
- **`qt_overlay.py` & `qt_widgets.py`:** Always-on-top click-through status pill with capture exclusion support (`WDA_EXCLUDEFROMCAPTURE`), live telemetry, quick `✕` close, and `✖ End (Exit SkyBlitz)` full application teardown.

### 3. BG Manager, Silent End Task & Admin Shortcuts
- **`non_display_manager.py` & `process_reaper.py`:** Terminates target processes and child trees silently by PID (`silent=True`) without spawning `WM_CLOSE` popups or stealing window focus, exposes `Maximize` / `Restore` window actions, reads live physical RAM via `GlobalMemoryStatusEx`, and guards core OS/SkyBlitz processes against accidental termination.
- **`fast_actions.py`:** Local sub-30 ms launchers for Windows admin tools (`Task Manager`, `Device Manager`, `Services`, `Control Panel`, `Disk Management`) and productivity workflows.

### 4. Custom `skill.md` Workflow & Streaming Folder Analyzer
- **`skill_loader.py`:** Validates imported `.md` skills (`128 KB` size cap, slug sanitization, YAML-style frontmatter parsing) inside `%LOCALAPPDATA%\SkyBlitz\skills` and formats enabled skills into clear `[Active Custom Skills]` / `[User Task]` blocks (`active_instructions()`, `max_chars=4000` in `qt_app.py`), while **`SafetyGate`** continues enforcing hard-deny shell rules, credential/payment `always_ask` prompts, and protected-process locks regardless of Turbo mode.
- **`folder_analyzer.py` & `folder_scan.rs`:** Line-by-line buffered streaming classifies multi-language repositories and checks Python syntax (`ast.parse` up to `2 MB` per file) without loading `20,000–1,000,000+` line files into RAM.

### 5. Local Credential Security via Windows DPAPI Vault
- **`storage.py` & `brain_process.py`:** Provider API keys are encrypted to the current Windows user with `CryptProtectData` (`gui_keys.dpapi.json`). Parent API-key environment variables are stripped before spawning the brain subprocess, only DPAPI-decrypted keys for the active provider are injected, local WebSocket IPC verifies HMAC-SHA256 proofs (`ws_client.py`), and logs are automatically scrubbed via `freefall/redact.py`.

---

## ⚡ Quick Launch, Installer & CLI

### Option A — Windows Installer & Standalone Bundle
1. Run **`SkyBlitz-Setup.exe`** to install SkyBlitz™ cleanly with Desktop & Start Menu shortcuts (`%LOCALAPPDATA%\Programs\SkyBlitz\SkyBlitz.exe`).
2. Or launch directly from CLI / diagnostics mode:
```powershell
.\SkyBlitz.exe                 # Launch the SkyBlitz™ Qt6 GUI
.\SkyBlitz.exe doctor          # Run environment & dependency diagnostics
.\SkyBlitz.exe --help          # Show full CLI options
```

### Option B — From Source (Python & Rust)
```powershell
# Launch GUI or CLI via unified skyblitz entrypoint (after activating .venv)
$env:PYTHONPATH = "src"
python -m skyblitz doctor
python -m skyblitz.gui
python -m skyblitz run --provider fake:demo --text "open calculator"
python -m skyblitz serve --port 8765 --app-provider gemini:gemini-3.5-flash-lite
```
- **Windows shortcut:** `SkyBlitz.bat`
- **Linux launcher:** `./SkyBlitz.sh`

---

## ✅ Verification Snapshot (`v1.0.1.1`)

| Suite / Check | Result | Scope |
| :--- | :---: | :--- |
| **Python QA Suites (`pytest`)** | **76 passed** | `test_skyblitz_upgrades_qa.py`, `test_non_display_manager.py`, `test_skyblitz_cursor.py`, `test_storage_paths.py`, `test_typing_focus_and_reaper.py` |
| **Rust Core (`cargo test`)** | **101 passed** | `freefall-client-core` (`--lib --locked`) |
| **Rust Windows (`cargo test`)** | **141 passed** | `freefall-windows` (`--lib --locked`) |
| **Frozen EXE Import & Live Probe** | **EXIT 0** | `SkyBlitz.exe --probe-import` (`win32api`, `pywintypes`, `pythoncom`, `win32con`, `win32gui`, `freefall.live.gemini`, `certifi`, `skyblitz.gui`, `freefall.gui.qt_app`) + Live WebSocket (`gemini-live:gemini-live-1`) |
| **macOS / Swift Tests** | **Not run on Windows** | Swift client modules authored under `app/Sources/`; native macOS build pending Swift toolchain verification |

---

## 🌍 Platform Availability & Roadmap

| Platform | Status | Architecture & Privacy Model |
| :--- | :---: | :--- |
| **Windows 10 / 11 (x64)** | ✅ **Available Now** | Native Qt6 UI + Win32 UIA/SendInput + Rust Windows Core + `SkyBlitz-Setup.exe` |
| **Linux (X11 / Wayland)** | ✅ **Available Now** | Native launcher (`./SkyBlitz.sh`) + Rust Linux client crates (`clients/linux/`) |
| **macOS (Swift)** | 🚧 **In Progress** | Native Swift client & `FreefallCore` modules (`SkillLoader.swift`, `FolderAnalyzer.swift`, `BackgroundManager.swift`, `CursorEngine.swift`) |
| **Mobile (Android / iOS)** | 🚧 **In Progress** | Architected as a **100% on-device, zero-server local build** for maximum privacy and offline control |

> **Keep SkyBlitz™ Updated:** Desktop automation hooks and OS APIs change frequently. Always update to the latest stable release to receive packaging fixes, UI polish, and security updates.

---

## 🌟 Vision & Core Philosophy

> **"AI has no emotions or consciousness — human intellect, creativity, and engineering judgment remain irreplaceable."**

- **Strictly Educational & Open Research:** Designed as an accessible learning gateway into computer vision, accessibility trees, process supervision, live audio/vision streaming, and multi-language software systems.
- **Human-First Engineering:** AI tools amplify speed, while architecture, safety constraints, craft, and responsibility belong to human engineers — inspiring students and builders to think beyond copy-paste prompting.
- **Originality & Attribution:** Directed by **Adwaid** and **Pacha International** under the **SkyBlitz™** trademark, engineered with **Antigravity**, **Claude**, and **Gemini**, expanding substantially beyond upstream open-source MIT foundations without affiliation with OpenAI or third-party AI vendors.

---

## ⚖️ License & Disclaimer

- **SkyBlitz™ Brand & Custom Terms:** Governed by [`LICENSE.md`](LICENSE.md) (**Adwaid & Pacha International**).
- **Upstream Open-Source Core:** Core MIT components remain under [`LICENSE`](LICENSE) (`Copyright (c) 2026 Freefall contributors`).
- **AS-IS Disclaimer:** SkyBlitz™ and all distributed executables, DLLs, and scripts are provided **"AS IS"** without warranty of any kind. Installing or running SkyBlitz™ constitutes full acceptance of [`LICENSE.md`](LICENSE.md); **users assume sole responsibility for all actions and outcomes**, and neither **Adwaid**, **Pacha International**, **Antigravity**, nor contributors assume liability for damages or issues arising from use.
