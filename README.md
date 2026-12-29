<div align="center">

<img src="assets/skyblitz-logo.png" alt="SkyBlitz Official Transparent Logo" width="440" />

# ⚡ SkyBlitz™

### **Multi-Language AI Voice, Vision & Desktop Automation Agent**

*Created & Directed by **Adwaith (Adwaid)** & **Pacha International** · Kollam, Kerala, India*  
*An **Antigravity** Human–AI Project built with **Antigravity**, **Claude**, and **Gemini***

<p>
  <img src="https://img.shields.io/badge/Brand-SkyBlitz%E2%84%A2-FF6233?style=for-the-badge" alt="SkyBlitz Trademark" />
  <img src="https://img.shields.io/badge/Owner-Adwaid%20%26%20Pacha%20International-5E9BFF?style=for-the-badge" alt="Adwaid & Pacha International" />
  <img src="https://img.shields.io/badge/Available-Windows%2010%2F11%20%7C%20Linux-0078D4?style=for-the-badge" alt="Windows and Linux" />
  <img src="https://img.shields.io/badge/In%20Progress-macOS%20%7C%20Local%20Mobile-1FA971?style=for-the-badge" alt="macOS and Mobile In Progress" />
  <img src="https://img.shields.io/badge/Purpose-Educational%20%26%20Research-F2A600?style=for-the-badge" alt="Educational Purpose" />
</p>

<p>
  <a href="#-vision--core-philosophy">Vision &amp; Philosophy</a> •
  <a href="#-platform-availability--updates">Platforms &amp; Updates</a> •
  <a href="#-multi-language-architecture">Multi-Language Stack</a> •
  <a href="#-key-capabilities">Capabilities</a> •
  <a href="#-installation--cli-commands">Installation &amp; CLI</a> •
  <a href="#-license--disclaimer">License &amp; Disclaimer</a>
</p>

</div>

---

## 🌟 Vision & Core Philosophy

> **"AI has no emotions or consciousness — human intellect, creativity, and engineering judgment remain irreplaceable."**

**SkyBlitz™** is an **educational & technological research project** built to explore how human creativity can partner with modern AI tools (**Antigravity**, **Claude**, and **Gemini**) to craft responsive native software across **Rust**, **Swift**, and **Python**.

- **Strictly Educational:** Designed as an open learning gateway into computer vision, accessibility automation, process management, real-time voice streaming, and cross-language systems engineering.
- **Human-First Engineering:** AI accelerates implementation, yet architecture, safety boundaries, aesthetics, and real-world responsibility come from human minds — empowering developers and students to solve hard problems rather than treating coding as generic text generation.
- **Ownership & Brand Identity:** Owned and directed by **Adwaid** and **Pacha International** under the **SkyBlitz™** trademark (`assets/skyblitz-logo.png`, AI-generated emblem customized for SkyBlitz). Built upon an upstream MIT open-source core (`Freefall contributors`, preserved in [`LICENSE`](LICENSE)) and substantially expanded with original SkyBlitz™ modules under [`LICENSE.md`](LICENSE.md).

---

## 🌍 Platform Availability & Updates

| Platform | Status | Execution & Privacy Model |
| :--- | :---: | :--- |
| **Windows 10 / 11 (x64)** | ✅ **Available Now** | Native Qt6 UI + Win32 UIA/SendInput + Rust Windows Core + Standalone `.exe`/DLL bundle |
| **Linux (X11 / Wayland)** | ✅ **Available Now** | Native launcher (`./SkyBlitz.sh`) + Rust Linux client crates (`clients/linux/`) |
| **macOS (Swift)** | 🚧 **In Progress** | Native Swift client & `FreefallCore` upgrades (`SkillLoader.swift`, `FolderAnalyzer.swift`, `BackgroundManager.swift`, `CursorEngine.swift`) |
| **Mobile (Android / iOS)** | 🚧 **In Progress** | Designed as a **100% on-device, zero-server local build** for maximum privacy and zero external network exposure |

> **Keep SkyBlitz Updated:** Because desktop automation and OS APIs evolve rapidly, always pull or install the latest stable release (`skyblitz update check` or latest GitHub build) to get bug fixes, UI refinements, and security improvements.

---

## 📸 Visual Showcase

<div align="center">
<img src="assets/skyblitz-ui-hero.png" alt="SkyBlitz Main Workspace — Simplified Control Deck, Skills Tab, BG Manager, and Live Voice" width="760" />

<br/><br/>

<table>
  <tr>
    <td align="center" width="55%">
      <b>⚙️ Provider &amp; DPAPI Key Vault</b><br/><br/>
      <img src="assets/skyblitz-settings.png" alt="SkyBlitz Settings — Providers, Custom Base URL, and Windows DPAPI Vault" width="440" />
    </td>
    <td align="center" width="45%">
      <b>🪟 Dynamic Overlay Start / Stop Pill</b><br/><br/>
      <img src="assets/skyblitz-overlay-pill.png" alt="SkyBlitz Floating Click-Through Pill" width="320" />
    </td>
  </tr>
</table>
</div>

---

## 🛠️ Multi-Language Architecture

SkyBlitz™ combines **Python**, **Rust**, **Swift**, **Shell**, **PowerShell**, and **Batch** so performance-critical native work doesn't rely on Python alone:

| Language | Directory Scope | Role & Native Modules |
| :--- | :--- | :--- |
| **Rust** | `clients/core/`, `clients/windows/`, `clients/linux/`, `clients/brain/` | Native Windows/Linux capture & UIA clients, `skills.rs` (`skill.md` registry), `folder_scan.rs` (constant-memory streaming folder analyzer), `silent_reaper.rs` & `win/system_ops.rs` (Silent End Task & Win32 window state ops), `cursor_accel.rs` (DPI scaling & acceleration) |
| **Swift** | `app/Sources/FreefallCore/`, `FreefallClient/`, `FreefallApp/` | Native macOS foundation & client (`SkillLoader.swift`, `FolderAnalyzer.swift`, `BackgroundManager.swift`, `CursorEngine.swift`) |
| **Python** | `src/skyblitz/`, `src/freefall/`, `scripts/` | Unified `skyblitz` CLI/GUI launcher, AI brain server, WebSocket/MCP loop, `SafetyGate`, simplified 60 FPS Qt6 UI (`qt_app.py`), `ax.query` Win32 UIA/popup walker (`ws_client.py`), DPI cursor controller (`skyblitz_cursor.py`), BG Manager (`non_display_manager.py`, `process_reaper.py`), `skill_loader.py`, `folder_analyzer.py` |
| **Shell / PowerShell / Batch** | `SkyBlitz.sh`, `SkyBlitz.bat`, `clients/windows/packaging/` | Cross-platform launchers, Linux `.venv` setup, MSI packaging & verification |

---

## 🎯 Key Capabilities

1. **Windows UIA, Popup Dialog & Small-Control Detection (`ws_client.py` + `ax.query`):**
   - Responds directly to brain `ax.query` lookups using Windows UI Automation (`ControlViewWalker`) + Win32 `EnumChildWindows` + visible popup/dialog detection (`#32768`, `#32770`, `WS_POPUP` prioritized via `layer=True`), capturing small buttons, toolbar icons, hyperlinks (`>= 4x4 px`), tabs, and scrollbars alongside `1280px` sharp screen frames.
2. **Zero-Latency DPI-Aware Cursor Engine (`skyblitz_cursor.py`, `cursor_accel.rs`, `CursorEngine.swift`):**
   - Automatic system DPI scaling (`GetDpiForSystem` / 96 DPI baseline), pointer acceleration, reduced double-click (`15 ms`) & smooth-glide (`42 ms`) timing, and automatic live OS drift synchronization.
3. **Simplified 60 FPS Qt6 Workspace & Dynamic Overlay (`qt_app.py`, `qt_overlay.py`):**
   - Calm primary strip (`Dry-run | Background | Drive | Guide` · `⚡ Turbo` · `● Live` · `More ▾`), tucking secondary toggles (`🔊 Voice`, `🎯 Cursor`, `🫥 Non-Display`, `📁 Analyze Folder`) neatly into a collapsible drawer.
   - Floating click-through pill (`WDA_EXCLUDEFROMCAPTURE`) features a dynamic **Start / Stop** toggle button for voice & execution.
4. **BG Manager & Silent End Task (`non_display_manager.py`, `process_reaper.py`, `silent_reaper.rs`):**
   - Terminates targeted apps and child trees directly by PID (`Silent end task uTorrent`, `End task pid 4321`) skipping `WM_CLOSE` popups and focus steals, plus direct `Maximize Task Manager` / `Restore` window controls and live system RAM usage telemetry (`GlobalMemoryStatusEx`).
   - Core Windows/macOS system processes and SkyBlitz itself are strictly protected.
5. **Custom `skill.md` Manager (`🧩 Skills` Tab) & Streaming Folder Analyzer:**
   - Import, toggle, and switch multiple `skill.md` instruction sets seamlessly with live prompt injection.
   - Constant-memory streaming folder scanner handles massive `20,000–1,000,000+` line files, classifies languages, and checks Python syntax via `ast.parse`.
6. **`<30 ms` Fast Actions & Admin Launchers (`fast_actions.py`):**
   - Instant local launch/control for apps, admin tools (`Task Manager`, `Device Manager`, `Services`, `Control Panel`, `Disk Management`), folders, searches, and media hotkeys.

---

## 📦 Installation & CLI Commands

### Quick Launch (From Source)
```powershell
git clone https://github.com/hymivel-max/SkyBlitz.git
cd SkyBlitz
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install PySide6-Essentials pillow mss pywin32 sounddevice httpx websockets numpy pydantic pydantic-settings anyio click python-dotenv certifi
```

Run diagnostics, CLI, or GUI using **`skyblitz`** commands:
```powershell
$env:PYTHONPATH = "src"
python -m skyblitz doctor
python -m skyblitz.gui
python -m skyblitz run --provider fake:demo --text "open calculator"
python -m skyblitz serve --port 8765 --app-provider gemini:gemini-3.5-flash-lite
```
Or double-click **`SkyBlitz.bat`** (Windows) / run **`./SkyBlitz.sh`** (Linux).

### Build Standalone Windows `.EXE` + DLL Bundle
```powershell
pip install pyinstaller
$env:PYTHONPATH = "src"
python -m PyInstaller --noconfirm --clean --distpath "D:\skyblits exe" --workpath "build\pyinstaller" packaging\windows\SkyBlitz.spec
```
Launch **`SkyBlitz.exe`** directly for the GUI, or run `SkyBlitz.exe doctor` / `SkyBlitz.exe --help` from PowerShell.

### Run Native Rust Tests
```powershell
cd clients
cargo test -p freefall-client-core -p freefall-windows --lib --locked
```

---

## 🛡️ Security, Privacy & Known Limitations

- **Local Credential Vault:** API keys are encrypted per-user with Windows DPAPI (`CryptProtectData`), scrubbed from logs (`redact.py`), and transmitted only over authenticated (`HMAC-SHA256`) loopback WebSockets.
- **System Limitations:** Dynamic UI tracking speed still depends on application accessibility tree compliance, OS focus rules, and third-party LLM API network latency. Core `SafetyGate` rules and protected-process locks remain active even in `⚡ Turbo` mode.

---

## ⚖️ License & Disclaimer

- **Custom License & Brand Notice:** See [`LICENSE.md`](LICENSE.md) for SkyBlitz™ ownership (**Adwaid & Pacha International**), brand/trademark notice, educational terms, and attribution.
- **Upstream Core License:** Upstream core modules remain under the MIT License in [`LICENSE`](LICENSE) (`Copyright (c) 2026 Freefall contributors`).
- **AS-IS Disclaimer & Acceptance of Risk:** This software is provided **"AS IS"** without warranty of any kind. Installing or using SkyBlitz™ signifies complete acceptance of [`LICENSE.md`](LICENSE.md). **Users assume full and sole responsibility for all risks, actions, and outcomes.** **Adwaid**, **Pacha International**, and contributors assume no liability for any damages or issues arising from operation.
