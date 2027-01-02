# 🤖 Prosenjit — Practical Assistant Inside (PAI)

### The Ultimate Cross-Platform Autonomous Personal AI Assistant — Engineered by Prosun Banerjee

[![Current Build](https://img.shields.io/badge/System%20Build-d.23.57.v-purple?style=for-the-badge)](#pai-system-specifications-summary)
[![Core Project](https://img.shields.io/badge/Core%20Project-Pi--Dell-blue?style=for-the-badge)](#pai-system-specifications-summary)
[![Security Patch](https://img.shields.io/badge/Security%20Patch-sys.knot.5.2%2Fv-emerald?style=for-the-badge)](#pai-system-specifications-summary)
[![Update Name](https://img.shields.io/badge/Update%20Name-Pi--Dell%202.2-cyan?style=for-the-badge)](#pai-system-specifications-summary)
[![Python](https://img.shields.io/badge/Python-3.11%20%7C%203.12%20%7C%203.13-3776AB?style=for-the-badge&logo=python&logoColor=white)](#requirements--os-compatibility)
[![Platforms](https://img.shields.io/badge/Platforms-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey?style=for-the-badge)](#requirements--os-compatibility)
[![Engine](https://img.shields.io/badge/Live%20Engine-Gemini%20Live%20API-4285F4?style=for-the-badge&logo=google&logoColor=white)](#overview)
[![License](https://img.shields.io/badge/License-CC%20BY--NC%204.0-orange?style=for-the-badge)](https://creativecommons.org/licenses/by-nc/4.0/)

A real-time, autonomous voice AI that can hear, see, speak, and control your computer on any operating system. Powered by Google's Gemini Live API for native bidirectional audio streaming, PAI delivers ultra-low latency, zero subscription costs, and total digital privacy.

---

# PAI System Specifications Summary
=================================

This document outlines the specific system parameters defined by the Creator, Prosun Banerjee.

- **Current System Build:** `d.23.57.v`
  *Description:* Representing the current determinative build state of the assistant (`23` major updates, `57` minor updates under `README.md`, `v` version).
- **Core Project Codename:** `Pi-Dell`
  *Description:* The foundational project designation defining the current operational phase.
- **Security Patch Status:** `sys.knot.5.2/v`
  *Description:* The current version of the active security patch and firewall integration.
- **Update Name:** `Pi-Dell 2.2`
  *Description:* The visual and feature release title encompassing the current AI enhancements.
- **Build Timestamp:** `2027-01-02 19:00`

## Main System Version Breakdown (`d.<MAJOR>.<MINOR>.v` · Active: `d.23.57.v`)

`d.23.57.v` follows PAI's strict determinative version tracking convention:

- **`d`:** Represents the **Determinative** versioning track, indicating unified system state tracking.
- **`23` (Major Update Counter):** Represents **`23` completed Major Updates** across the P.A.I. core architecture.
- **`57` (Minor Update Counter):** Represents **`57` completed Minor Updates** tracked and documented in this `README.md` under Major Update `23`.
- **`v`:** Indicates standard **version** identifier suffix.

> **Versioning & README Maintenance Rule:** Every single **major** or **minor** update must keep `README.md` (alongside [`ui.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/ui.py) `APP_VERSION` and [`core/holo_ops_widget.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/holo_ops_widget.py)) synchronized with **what changed, why, problems/bugs encountered, and how they were fixed**. Minor updates increment the minor counter (`d.23.57.v` → `d.23.58.v`), and major updates increment the major counter and reset the minor counter (`d.24.0.v`).

## Security Version Breakdown (sys.knot.5.2/v)

`sys.knot.5.2/v` designates the active security patch architecture and biometric firewall integration:

- **sys.knot:** System Knot represents the security patch designation, `SecurityVault` HMAC integrity manifest (`integrity.sig`), and Creator 3D Face + Passive Voice enforcement.
- **5.2/v:** Active hardened security patch release encompassing Creator-gated telephony, social publishing, sales ledgers, destructive desktop guardrails, and unattended workflow holds.

## Security Philosophy

PAI is architected with a primary focus on maximizing data confidentiality and system security, designed to exceed the specific security benchmarks of other personal AI counterparts like Rudra. Upgrades are batched cumulatively for deployment under Creator biometric custody.

---

## 💡 The Core Idea & Why PAI Stands Apart

Most conventional voice assistants are either **passive text chatbots with text-to-speech wrappers** or **cloud-tethered corporate appliances** designed to collect telemetry and sell ecosystem services.

**PAI (Practical Assistant Inside)** was created from a fundamentally different philosophy:

1. **Digital Sovereignty & Zero Subscriptions:** No monthly SaaS fees, no hidden cloud servers, no account logins, and zero corporate tracking. All credentials, configurations, and long-term memory remain strictly on your local disk.
2. **Deep Desktop Operating Agency:** PAI does not just talk about computing — it **drives the machine**. It launches applications, organizes workspaces, manages windows, controls hardware volume/brightness, captures screen and webcam contexts, automates web browsers, and reads local documents.
3. **GPU-Free Software Holographic Rendering:** A lightweight, software-rendered 3D holographic avatar built on MediaPipe geometry and PyQt6 `QPainter`. It runs at high frame rates with natural facial acting, blinking, and ~50 visemes per second without needing an expensive dedicated GPU.
4. **Resilient Six-Tier Model Fallback Ladder & Offline Failover:** Instead of failing or freezing when an AI model hits rate limits or server timeouts, PAI automatically falls back through an empirical 6-tier Gemini REST/Live ladder (`core/gemini.py`) with intelligent cooldowns and offline `OllamaOfflineEngine` failover (`llama3:latest` / `qwen2.5vl:3b`).
5. **Non-Destructive Safety with UI Token Gates:** Actions that alter files or system configurations register automatic reverse operations in an undo stack. Irreversible commands (like system shutdown or network toggle) require a hardware-level confirmation token issued exclusively by the UI.

---

## 🧠 Knowledge & Research Origins: Discovering MediaPipe

The realization of PAI's software-rendered holographic avatar originates directly from deep exploration into **Google AI Edge and MediaPipe's computer vision research**, specifically surrounding real-time face mesh topologies, landmark graphs, and geometric facial reconstruction.

### 1. The Research Breakthrough
During architectural research into lightweight computer vision pipelines on [Google AI Edge / MediaPipe](https://github.com/google-ai-edge/mediapipe), the primary engineering challenge was: *How can an AI assistant possess an expressive, biologically authentic face without requiring heavy 3D game engines (Unity/Unreal), 500 MB avatar assets, or dedicated GPU hardware?*

Traditional 3D avatars require compute-heavy rendering engines, skeletal skinning shaders, and GPU rasterization. MediaPipe's canonical 3D face model solved this problem at the mathematical level:
- **468 Measured Anatomical Vertices:** Rather than an artificial graphic artist mesh, MediaPipe's canonical model provides 468 measured human facial vertices and 898 Delaunay triangles mapped in normalized 3D coordinate space.
- **Microscopic Asset Footprint:** The entire face model file (`core/face_model.obj`) is merely **25 KB**, loading into RAM in a fraction of a millisecond with zero runtime model download overhead.

### 2. How MediaPipe Geometry Drives PAI's Avatar
By extracting and indexing specific landmark rings from MediaPipe's topology, PAI translates vocal audio and internal state into live facial kinematics:
- **Viseme Lip Articulation:** Real-time speech formants and Unicode phonemes deform the MediaPipe inner and outer lip contour vertices (rings 0, 13, 14, 17, 37, 61, 84...) at ~50 mouth shapes per second.
- **Natural Gaze & Eyelids:** MediaPipe eye contour indices dynamically track blinking cycles, gaze saccades between fixations, and thoughtful squints during thinking phases.
- **Pure Software Rendering Pipeline:** PAI projects these 3D coordinates onto a 2D viewport using pure affine vector math and draws the lit polygonal wireframe directly with `PyQt6.QPainter`. The result is a smooth, reactive holographic avatar consuming only ~1.2% CPU.

---

## 🖥️ Live Dashboard & State Visualization

The PAI Heads-Up Display (HUD) provides complete real-time situational awareness. The central holographic face reflects the internal state of the assistant through gaze direction, eyelid openness, and eye pupil color coding.

| **Listening Mode** | **Thinking Mode** | **Speaking Mode** |
| :---: | :---: | :---: |
| ![PAI Listening Mode](image/PAI%20Listening%20mode.png) | ![PAI Thinking Mode](image/PAI%20Thinking%20mode.png) | ![PAI Speaking Mode](image/PAI%20Speaking%20mode.png) |
| **Active Gaze · Emerald Glow**<br>Audio waveform tracks microphone input. Ready for voice or keyboard input. | **Thoughtful Gaze · Gold Glow**<br>Model processes input via Gemini ladder. Zero UI stutter or thread freezing. | **Phonetic Lip-Sync · Amber Glow**<br>Formant-synced mouth movement (~50 fps). Audio waveform tracks PAI's voice. |

### Dashboard Interface Elements

- **SYS MONITOR (Top-Left):** Real-time hardware telemetry tracking CPU utilization, RAM consumption, network throughput, GPU status, uptime, active processes, and OS platform.
- **ACTIVITY LOG (Top-Right):** Clean, real-time audit log of system events, tool invocations, audio statuses, and memory reads.
- **FILE UPLOAD (Middle-Right):** Instant multi-modal drop zone supporting images, video, audio, PDFs, source code, and structured data files.
- **COMMAND INPUT & CONTROLS (Bottom-Right):** Hybrid command input field, instantaneous `INTERRUPT [ESC]` button, and live microphone status indicator.
- **HEADER DECK CONTROLS (Top-Left):** Active build badge (`d.23.57.v`), setup drawer (`⚙`), and native PyQt6 holographic toggles (`◈ 3D`, `❖ DECK`, `⚡ OPS`).
- **SECURITY & CORE STATUS:** Enforced by `sys.knot.5.2/v` (`SecurityVault` HMAC-SHA256 manifest + Creator 3D Face & Passive Voice biometrics).

---

## 🔮 **FUTURE ROADMAP: PAI ∂ 2.0 ("Dev Mode")**

The upcoming generation release, **PAI ∂ 2.0**, introduces major system expansions, architectural refactorings, security patch upgrades, and the flagship **Developer Mode ("Dev Mode")**.

![PAI Dev Mode Visualization](image/future%20update.png)

### Key Highlights of PAI ∂ 2.0

- **Dedicated Wake Word:** Activate instantly with the vocal phrase:
  > **`"Prosenjit enable developer mode"`**
- **Cybernetic Crimson HUD Transformation:** Upon activation, the entire HUD transitions from calm cyan to aggressive high-alert **Crimson Red**, complete with glowing red wireframe vertex lighting, high-contrast telemetry panels, and the prominent **`[ Dev mode activated ]`** HUD status beacon.
- **Deep Codebase & Workspace Intelligence:**
  - Full AST indexing of local Git repositories and active coding workspaces.
  - Multi-file automated code editing, refactoring, and linting routines.
  - Integrated terminal execution with real-time build and error tracing.
  - Direct shell script synthesis with explicit sandboxed confirmation boundaries.
- **Next-Gen Security Specification (`Sys Knot ∇`):**
  - Upgrading from `Sys Knot 4.0.3-v` to the target **`Sys Knot ∇` (Nabla/Del)** architecture.
  - Hardened cryptographic protection for local confidential repositories, preventing unauthorized automated read/write operations outside project roots.
- **Offline Code LLM Fallback:** Hybrid local-model routing for offline code comprehension and local diff generation when internet access is unavailable.

#### Implemented in Active Build (`Dev Mode` v1 — `core/dev_mode.py`, `actions/dev_mode.py`)

- **Live Trigger Phrases & Toggle:** Voice or text commands **`"Prosenjit enable developer mode"`** / **`"Prosenjit disable developer mode"`** (or the header **`DEV`** button) toggle Dev Mode behind Creator security verification (`dev_mode` in `CREATOR_ONLY_TOOLS`).
- **Role-Specific Dev Mode & Creator Voice-Fallback Commands:**
  - **Normal User:** **`"activate dev mode"`** (switches HUD to Dev Mode; `CREATOR_ONLY_TOOLS` remain locked).
  - **Creator Custody:** **`"initialized dev mode code 10"`** *(standard `"activate dev mode"` is rejected in Creator custody)*.
  - **Creator Voice-Fallback Override** *(if voice is unrecognized after Creator 3D face verification)*: **`"creator in code initialized activate PAI code green"`** restores full Creator custody without bypassing 3D face verification.
- **Cybernetic Crimson HUD Transformation:** Shifts the entire HUD (orb, floating `OrbWidget`, wireframe avatar, translucent glass panels, and borders) to Crimson Red (`#ff1e3a`), displays the **`[ Dev mode activated ]`** header beacon with the active workspace name, and upgrades the bottom-left badge to **`SYS KNOT ∇`**. Deactivating restores the previous accent theme and `SYS KNOT 4.0.3-V`.
- **Workspace AST Indexer & Linter:** Pure-stdlib Python `ast` symbol indexing (classes, functions, line counts, file extensions, syntax errors, and Git branch/status snapshot) plus AST syntax linting inside the active workspace root.
- **Sandboxed Terminal & `Sys Knot ∇` Guard:** Path-escape checks (`is_path_within_root`), Python traceback location extraction, and destructive-command gating routed through the UI confirmation banner (`core/confirm.py`).
- **Offline Local Code LLM Hook:** Checks `http://127.0.0.1:11434` (Ollama) locally without sending source code off-device; falls back cleanly with setup guidance when no local Ollama server/model is installed.

---

## 🏛️ System Architecture & Workflow

PAI is architected into modular, decoupled layers to maintain a strict separation of concerns, thread safety, and sub-second responsiveness.

```
                      ┌───────────────────────────────────────────┐
                      │            USER INTERACTION               │
                      │  Voice (Mic/Wake Word)  │ Keyboard / Files│
                      └─────────────────────┬─────────────────────┘
                                            │
                                            ▼
                      ┌───────────────────────────────────────────┐
                      │              CORE ENGINE                  │
                      │ ┌───────────────┐       ┌───────────────┐ │
                      │ │ Audio Devices │       │ Hotkey Engine │ │
                      │ │ (DirectSound) │       │ (Ctrl+Space)  │ │
                      │ └───────┬───────┘       └───────┬───────┘ │
                      │         │                       │         │
                      │         ▼                       ▼         │
                      │ ┌───────────────────────────────────────┐ │
                      │ │        Acoustic Echo Guard            │ │
                      │ └───────────────────┬───────────────────┘ │
                      └─────────────────────┼─────────────────────┘
                                            │
                    ┌───────────────────────┴───────────────────────┐
                    │                                               │
                    ▼                                               ▼
      ┌───────────────────────────┐                   ┌───────────────────────────┐
      │     GEMINI LIVE API       │                   │    GEMINI REST LADDER     │
      │  Bidirectional Audio Stream│                  │  6-Tier One-Shot Fallback │
      │  Low-Latency Live Dialogue│                   │  Active Outage Cooldowns  │
      └─────────────┬─────────────┘                   └─────────────┬─────────────┘
                    │                                               │
                    ▼                                               ▼
      ┌───────────────────────────┐                   ┌───────────────────────────┐
      │   VISEME & AVATAR RIG     │                   │     TOOL DISPATCHER       │
      │ Formant Extraction (~50Hz)│                   │ ┌───────────────────────┐ │
      │ 468-Vertex Software Mesh  │                   │ │ OS & Window Control   │ │
      │ Real-time QPainter HUD    │                   │ │ Browser Automation    │ │
      └───────────────────────────┘                   │ │ File Controller & Undo│ │
                                                      │ │ Hardware Telemetry    │ │
                                                      │ └───────────────────────┘ │
                                                      └─────────────┬─────────────┘
                                                                    │
                                            ┌───────────────────────┴─────────────┐
                                            │                                     │
                                            ▼                                     ▼
                              ┌───────────────────────────┐         ┌───────────────────────────┐
                              │     LOCAL MEMORY STORE    │         │  UI CONFIRMATION GATE     │
                              │ Budgeted Prompt Index     │         │ Hardware UI Token Issued  │
                              │ Sub-ms Local JSON Recall  │         │ For Irreversible Actions  │
                              └───────────────────────────┘         └───────────────────────────┘
```

### End-to-End Processing Workflow

1. **Audio Capture & Echo Isolation:** Audio inputs stream through measured native host APIs (DirectSound on Windows). The acoustic echo guard drops system audio feedback before it can re-trigger the microphone.
2. **Bimodal Processing:**
   - **Live Conversation:** Directly streams full-duplex audio through Gemini Live API over WebSockets.
   - **One-Shot & Visual Queries:** Routed through the 6-tier Gemini REST/Live fallback ladder (`core/gemini.py`) with connection pooling, explicit timeouts, and offline Ollama failover.
3. **Viseme Lip-Sync & Face Mesh Rig:** Transcripts and audio formants are converted into 50 mouth shapes/second, driving the software 3D face mesh in real time.
4. **Execution & Reversibility:** Tool calls invoke isolated action handlers. Destructive actions trigger a UI confirmation token, while file mutations register inverse actions on the undo stack.

---

## 📊 Empirical Benchmarks & Test Results

The architecture of PAI has been rigorously profiled and benchmarked across real-world workloads:

### 1. Pi-Dell 2.2 Model & Response Latency Benchmark (`2027-01-02 19:00`)

Every live, offline, and side-call path has been profiled and hardened with dead-model pruning, keep-alive connection pooling, aggressive `320 ms` turn endpointing, sentence-sliced offline streaming, and a `<100 ms` local intent fast-path:

| Execution Path / Tier | Baseline Before | Active `d.23.57.v` Result | Notes / Cooldown |
| --- | --- | --- | --- |
| **`gemini.call` (`FAST` · pooled)** | `5,266.9 ms` | **`356.8 ms`** (`1,258.3 ms` cold) | Dead `404` models removed; `turn_complete` early exit |
| **Local Fast Router (`core/fast_router.py`)** | `~1,800 ms` LLM round-trip | **`80.0 ms`** warm | Unambiguous OS/media/app controls (`SecurityManager` gated) |
| **Offline `OllamaOfflineEngine` (`llama3:latest`)** | `10,483.7 ms` cold / `~4,470 ms` warm | **`1,523.7 ms`** warm streamed TTFA | Clause-sliced streaming + persistent SAPI synthesis |
| **`gemini-3.1-flash-lite` / `gemini-3-flash-preview`** | — | **`~1.02–1.04 s`** REST probe | Primary healthy REST tiers ahead of Live fallback |
| **`gemini-2.5-flash` (REST)** | — | **`~1.31–2.69 s`** | Complex fallback / grounded `SEARCH` tier |
| **Cloud `Gemini Live` Audio (`models/gemini-3.1-flash-live-preview`)** | `~1.8–2.3 s` perceived turn gap | `320 ms` VAD + `48 ms` initial flush | External Google server floor remains `~794.4 ms` TTFA |

> **Latency Summary:** Local, offline, and one-shot pipelines achieve **`66%–95.5%`** measured turnaround reductions, while Live cloud voice turns use `proactive_audio=False`, `thinking_enabled=False`, `CHUNK_SIZE=512`, and `48 ms` speech-onset bursts.

### 2. Audio Subsystem & Latency Profile

| Host Audio Driver | Buffer Latency | Observed Behavior | Deployment Decision |
| --- | --- | --- | --- |
| **DirectSound (Input)** | ~18 ms | Zero dropped frames, robust callback mode | **Selected for Microphone** |
| **MME (Output)** | ~22 ms | Consumed smoothly in real-time | **Selected for Speakers** |
| **DirectSound (Output)** | 0.00 ms | PortAudio silent sink (audio swallowed) | Rejected during startup probe |
| **WASAPI (Shared)** | N/A | Fails on non-48kHz hardware resampling | Avoided for shared compatibility |

### 3. Subsystem Performance Telemetry

- **Avatar Render Cost:** ~1.2% CPU overhead on modern 6-core processors (zero GPU required).
- **Wake Word Detection:** ~1.8% background CPU load using quantized local ONNX / SAPI triggers.
- **Persistent Fact Extraction (`MemoryConsolidator`):** `< 2 ms` deterministic extraction per turn synced to `long_term.json` & PostgreSQL `cognitive_memory_facts`.
- **Active Tool & Plugin Registry:** **`32 active`** built-in actions (with parallel AST pre-validation) + **`3 active`** plugins + **`80` HMAC-signed** files in `SecurityVault`.

---

## ⚡ Quick Start & Installation

### 1. Prerequisites

- **Operating System:** Windows 10/11, macOS, or Linux
- **Python:** 3.11, 3.12, or 3.13
- **Hardware:** Microphone and speakers/headphones
- **Gemini API Key:** Free key from [Google AI Studio](https://aistudio.google.com/app/apikey)

### 2. Step-by-Step Setup

```bash
# 1. Clone the repository
git clone https://github.com/probanjee/PAI.git
cd PAI

# 2. Set up virtual environment
python -m venv .venv

# Windows:
.venv\Scripts\activate

# macOS / Linux:
source .venv/bin/activate

# 3. Run the automated installer (installs current OS packages + Playwright)
python setup.py

# 4. Launch PAI
python main.py
```

### 3. First-Run Configuration

- On initial launch, a setup prompt will ask for your **Gemini API Key** (saved locally in `config/api_keys.json`).
- Open **⚙ SETUP → WAKE WORD** to download the offline local wake word model in one click.
- Use **Ctrl+Space** to trigger Push-to-Talk at any time.

---

## 📞 How to Make Phone Calls with P.A.I. (User Manual)

P.A.I. can call **you** or **other people**, speak with a real human-like voice, start the conversation in **English**, listen to the answer, automatically switch to **whatever language the person speaks** (Hindi, Bengali, English, Spanish, etc.), and save the transcript afterward — all with **`$0` paid calling APIs**.

![P.A.I. OPS.06 CALLS Operations Deck](image/ops_calls_manual.png)

---

### Step 1: Pick the Method That Matches Your Phone (10-Second Guide)

| What Phone You Have | What You Want to Do | Choose This Option | Extra Cost |
| :--- | :--- | :--- | :--- |
| **iPhone (with 5G/4G or Wi-Fi anywhere)** | P.A.I. rings **your iPhone lock screen** even away from home | **Option A — Free Linphone App (`SIP`)** | **`$0` forever** |
| **iPhone or SIM-less Android (no extra app)** | Answer a quick P.A.I. call in your **phone browser** | **Option B — Browser / Companion (`WS API`)** | **`$0` forever** |
| **iPhone near your Windows 11 PC** | P.A.I. dials **other people's normal mobile numbers (`+91...`)** using your iPhone eSIM | **Option C — Windows Phone Link (`iPhone HFP`)** | **`$0` extra** *(uses your SIM plan)* |
| **Android phone WITH an active SIM** | P.A.I. dials **other people's normal mobile numbers (`+91...`)** using your Android SIM | **Option D — Android USB/Wi-Fi (`Android ADB`)** | **`$0` extra** *(uses your SIM plan)* |

> **Before Your First Call (Built-in Safety):**
> 1. **Creator Lock:** Make sure P.A.I. has recognized you in **Creator Mode** (3D Face + Voice verified). Guest/normal users cannot place calls.
> 2. **Approval Card:** Every time you ask P.A.I. to call someone, a confirmation banner pops up showing **who it is calling** and **what it will say**. Click **Confirm** (or edit the text first). P.A.I. never secretly dials without your permission.

---

### Step 2: What Each Button on the Call Screen Does

Open calls anytime by clicking **`⚡ OPS`** at the top-left of P.A.I. → **`📞 CALLS`**:

1. **Top Status Line (`SIP=UNSET | WS_API=READY | iPhone_HFP=UNPAIRED | Android_ADB=READY`)**
   - **`READY`**: Ready to place calls right now.
   - **`UNSET`**: Needs one-time free login info entered in **`SETUP`**.
   - **`UNPAIRED`**: Phone is not connected over Bluetooth to your PC yet.
2. **Dropdown Menu (`AUTO`):** Leave it on **`AUTO`** and P.A.I. picks the best ready connection automatically — or pick a specific method manually.
3. **Left Text Box (`Boss, +91..., or sip:...`):** Type who you want to call (a saved name like `Boss` or `Rohit`, a phone number like `+919876543210`, or a SIP address).
4. **Right Text Box (`Optional update / relay message...`):** Type an update or message you want P.A.I. to read aloud on the call.
5. **Buttons:**
   - **`SETUP`** — Opens the one-time setup popup for free SIP login or push alerts.
   - **`PREFLIGHT`** — Refreshes the status line to check which phones are connected.
   - **`CALL BOSS`** — Calls you right away (*"Hello, boss. Are you busy?"*, or shares the update you typed).
   - **`MAIL ALERT`** — Scans your unread Gmail for job interview shortlists and prepares a call message for you.
   - **`RELAY MSG`** — Calls the person in the left box and delivers your message from the right box.
   - **`HANGUP`** *(Red)* — Ends the active call immediately.
6. **Bottom Box (`No recorded phone calls yet.`):** Shows your past call history, call status, and detected language.

---

### Step 3: One-Time Setup Instructions

#### Option A — Ring Your iPhone Lock Screen Anywhere (`$0` Forever via Free Linphone App)
1. On your **iPhone**, install the free **Linphone** app from the App Store.
2. Sign up for **two free accounts** on **`sip.linphone.org`** (no credit card needed):
   - **Account 1** → For your **iPhone** (sign into Linphone on your iPhone with this account).
   - **Account 2** → For **P.A.I.** (so P.A.I. can call Account 1).
3. Inside your iPhone’s Linphone & iOS Settings, make sure **Notifications**, **Push Notifications**, **CallKit**, and **Microphone** are turned **ON** (this lets calls wake a locked iPhone).
4. In P.A.I., go to **`⚡ OPS` → `📞 CALLS` → `SETUP`** and fill in:
   - **SIP Server:** `sip.linphone.org`
   - **PAI SIP Username & Password:** Your **Account 2** username and password.
   - **iPhone Target SIP URI:** `sip:<Account1_username>@sip.linphone.org`
5. Click **`Save`**, then click **`PREFLIGHT`**. Status changes to **`SIP=READY`**.

#### Option B — Zero-App Phone Browser Call (`$0` Forever · Already `READY`)
*(No external calling account needed — works on your iPhone or even a SIM-less Android on Wi-Fi.)*
1. **Home Wi-Fi Pairing:** Click **Remote Control** inside P.A.I. and scan the QR code with your phone camera. When Safari/Chrome shows the local certificate notice once, tap **Continue / Visit Website** so microphone access works.
2. **Answering Calls:** When P.A.I. places a call, a **`📞 Incoming PAI Voice Call`** card pops up on the P.A.I. Remote phone screen — tap **`📲 Tap to Answer Call`** and press the green **`Answer`** button.
3. **Optional Lock-Screen Push Alerts Anywhere:** Install the free **ntfy** app on iPhone, subscribe to a private topic word (example: `pai-calls-prosun`), and paste that word in P.A.I. **`SETUP` → `ntfy.sh Push Topic`** (plus your free Tailscale or Cloudflare tunnel URL in **`Public WSS Base URL`** if calling away from home Wi-Fi).

#### Option C — Dial Real `+91...` Numbers Using Your iPhone eSIM (Near PC Only)
1. Open **Phone Link** on your Windows 11 PC, select **iPhone**, and scan the QR code with your iPhone Camera.
2. Accept the Bluetooth pairing code on both screens and turn **Sync Contacts / Notifications ON** in iPhone Bluetooth settings for your PC.
3. Keep your iPhone nearby with Bluetooth turned on. Click **`PREFLIGHT`** in P.A.I. until **`iPhone_HFP=READY`** appears.
   - *Tip:* If you renamed your iPhone (not containing `"iPhone"`), type that name into **`SETUP` → `iPhone BT Name Hint`**.
4. **Apple Restrictions to Keep in Mind:** Your iPhone must stay near the PC on Bluetooth, stay awake/unlocked if iOS asks permission before dialing, and you must keep the small Windows Phone Link call bar open until the call finishes.

#### Option D — Dial Real `+91...` Numbers Using an Android Phone (Only If Android Has a SIM)
1. Put a working SIM card into the Android phone, enable **USB Debugging** in Android **Developer Options**, plug it into your PC (or pair Wi-Fi ADB), and tap **Allow** on the phone prompt.
2. Pair the Android phone with Windows **Bluetooth Settings** so call sound uses Windows Hands-Free audio.
3. Click **`PREFLIGHT`** in P.A.I. and confirm **`Android_ADB=READY`**.

---

### Step 4: How to Use It Every Day (Buttons or Voice)

#### 1. Save Contacts Once
Say out loud or type in chat:
- `"Save contact Rohit +919876543210"`
- `"Save contact Boss sip:yourname@sip.linphone.org"`

#### 2. Place a Call by Voice or Button
- **Check in on you:** Say **`"PAI, call Boss and check if he's busy"`** (or click **`CALL BOSS`**)
  - *P.A.I. says:* `"Hello, boss. Are you busy?"`
- **Give a project update:** Type an update in the message box and click **`CALL BOSS`**, or say **`"Call Boss and give a small update about the project"`**
- **Check Gmail for interview shortlists:** Click **`MAIL ALERT`** or say **`"Check my mail for interview shortlists"`**
  - *P.A.I. prepares:* `"Hello, boss. I've checked your mail — <Company> shortlisted you for their interview for <Job Role>."`
- **Deliver a message to someone else:** Type `Rohit` (or `+919876543210`) in Box 1, type the message in Box 2, and click **`RELAY MSG`** (or speak: **`"Call Rohit and tell him please push the CAD repo tonight"`**)
  - *P.A.I. says:* `"Hello Rohit. I'm PAI, Prosun's assistant. He asked me to deliver this message: ..."`

#### 3. Talking & Hanging Up
1. Wait for P.A.I. to finish its **Turn 1 English greeting**.
2. Reply naturally in **any language** (for example, Hindi or Bengali) and **pause ~1 second** when you finish speaking.
3. P.A.I. automatically detects your language, replies in that language, and when done click red **`HANGUP`** (or just say **"Bye / Talk later"**).

---

### Troubleshooting Quick Fixes

| Problem | Easy Fix |
| :--- | :--- |
| **`SIP=UNSET` shows on screen** | That’s normal until you enter your free `sip.linphone.org` login inside **`SETUP`**. Meanwhile **`WS_API=READY`** already works with zero setup. |
| **My iPhone browser didn't ask for Mic (`WS API`)** | iOS Safari blocks microphones on plain `http://`. Make sure you opened the **`https://`** QR/Remote Control link and accepted the certificate once. |
| **It says `iPhone_HFP=UNPAIRED`** | Open Windows **Phone Link**, verify Bluetooth pairing succeeded, and check Windows Sound settings for *Hands-Free HF Audio*. |
| **No sound when calling `+91...` without a SIM in Android** | A SIM-less Android cannot dial mobile networks. Leave Target as `Boss` (to ring your iPhone via `Option A`/`B`) or pair your iPhone with Phone Link (`Option C`). |

---

## 📋 Requirements & OS Compatibility

| Component | Specification | Supported Systems | Notes |
| --- | --- | --- | --- |
| **OS** | Windows 10/11, macOS, Linux | Cross-Platform | Native APIs used per OS |
| **Python** | 3.11 – 3.13 | All | Tested & verified |
| **Display** | Any 1080p+ display | All | Fullscreen (`F11`) or floating HUD |
| **Audio I/O** | 16kHz+ Mic, 24kHz+ Output | All | Dynamically calibrated at startup |
| **GPU** | Not required | All | Software rendered via `QPainter` |
| **Browser Engine** | Chromium (Playwright) | All | Auto-installed by `setup.py` |

---

## 🗂️ Project Structure

```text
PAI/
├── main.py                      # Core loop: Gemini Live API, audio I/O, Ollama failover & tool dispatch
├── ui.py                        # PyQt6 HUD (d.23.57.v · Pi-Dell 2.2 · sys.knot.5.2/v), waveform & deck buttons
├── setup.py                     # OS-aware dependency installer and environment verification
├── requirements.txt             # Python packages with platform-specific environment markers
├── actions/                     # 32 auto-discovered active action modules (+ 4 internal subsystem modules)
│   ├── autonomous_think.py      # Deep continuous tactical thinking engine (v2.0.0)
│   ├── autonomous_workflows.py  # Unattended away-from-room DAG pipelines & Creator approval holds (v2.0.0)
│   ├── phone_call.py            # Multi-transport $0 calling: Free SIP, Full-Duplex WS API, iPhone HFP & Android HFP (v2.1.0)
│   ├── computer_control.py      # Direct I/O + Observe->Plan->Act->Verify autonomous desktop tasks (v2.0.0)
│   ├── social_manager.py        # Multi-platform social campaign planner, scheduler & gated publishing (v2.0.0)
│   ├── sales_tracker.py         # Sales ingestion (CSV/XLSX/JSON/Gmail) & IsolationForest anomaly insights (v2.0.0)
│   ├── visual_intelligence.py   # Dual-GPU Visual Engine action interface (ComfyUI / SAM2 / SF3D)
│   ├── holo_studio.py           # Native PyQt6 3D Holographic Studio launcher (.glb/.obj/.stl & SDXL, v2.1.0)
│   ├── dev_mode.py & dev_agent.py  # Cybernetic Dev Mode HUD + workspace AST indexer & sandboxed runner
│   ├── cognition_control.py     # Persistent cognition & empathy action controller
│   ├── iot_hub.py               # Zero-cost MQTT / LAN HTTP / Wake-on-LAN / TinyTuya IoT controller
│   ├── tactical_advisor.py      # ML telemetry & routine predictor controller
│   ├── physical_control.py      # OpenCV motion/presence + Qwen2.5-VL physical robot safety bounds
│   ├── intel_dashboard.py       # Native dashboard telemetry & status card actions
│   ├── code_helper.py & leetcode_solver.py  # Code assistance & algorithmic problem solver
│   ├── web_search.py            # Multi-mode grounded web search (Gemini + DuckDuckGo)
│   ├── open_app.py & browser_control.py     # Cross-platform app launcher & Playwright automation
│   ├── file_controller.py & file_processor.py # Undo-journaled file ops & document extraction
│   ├── computer_settings.py & desktop.py    # Volume, brightness, network, power & desktop workspaces
│   ├── send_message.py & reminder.py        # Messaging integrations & OS-native reminders
│   ├── weather_report.py & location.py      # Real-time weather & geolocation lookup
│   ├── flight_finder.py & game_updater.py   # Travel query & game library update automation
│   ├── video_player.py & youtube_video.py   # Floating holographic HUD media player & YouTube playback
│   └── background_monitor.py, proactive.py, screen_processor.py, system_monitor.py  # Internal/subsystem modules
├── plugins/                     # 3 active hot-loaded plugins (gmail_reply, gods_eye_view, whatsapp_reply)
├── cognitive_engine/            # Autonomous AI & Operations backends (PostgreSQL + local JSON)
│   ├── cognition/               # Episodic TF-IDF recall, empathy smoothing & CognitiveMemoryFact
│   ├── iot/                     # MQTT/HTTP/WoL IoT device broker & state persistence
│   ├── tactical/                # IsolationForest anomaly detection & routine modeling
│   ├── physical/                # OpenCV + Qwen2.5-VL + MuJoCo safety bounds & E-Stop
│   ├── social/                  # SocialCampaign, SocialPost, SocialMetricRecord & analytics
│   ├── sales/                   # SalesRecord, SalesInsight, CSV/XLSX/Gmail parser & anomaly engine
│   └── workflows/               # PresenceDetector (Win32 idle/lock/cam) & AutonomousWorkflowEngine
├── visual_engine/               # Dual-GPU Visual Intelligence Engine (HP Omen + Lenovo Legion 5i)
├── memory/                      # Durable state, config & consolidated long-term memory stores
├── core/                        # Subsystems, holographic widgets & security custody
│   ├── holo_ops_widget.py       # Native 6-tab Operations Deck (OPS.06: Calls/Memory/Control/Social/Sales/Autopilot)
│   ├── holo_cognitive_widget.py # Native Sovereign Deck (SOV.05: Cognition/IoT/Tactical/Physical CV)
│   ├── holo_3d_viewer.py        # Pure-Python .glb/.obj/.stl renderer & MediaPipe hand gestures
│   ├── telephony/               # audio_utils, sip_transport ($0 Linphone), ws_call_transport, iphone_phonelink_bridge, android_hfp_bridge, mail_alert_watcher
│   ├── desktop_agent.py         # Bounded UIA + Vision Observe->Plan->Act->Verify controller
│   ├── memory_consolidator.py   # Automatic cross-restart fact extraction & Postgres/JSON sync
│   ├── fast_router.py           # <100 ms local fast-path router for deterministic commands
│   ├── latency_tracker.py       # Rolling thread-safe latency telemetry (`side_call`, `offline`, `live`)
│   ├── security.py & biometrics.py & security_vault.py  # sys.knot.5.2/v biometric & HMAC guard
│   ├── gemini.py & ollama_offline.py                    # Pooled 6-tier REST/Live ladder & streamed Ollama
│   ├── confirm.py & undo.py                             # Approval gates & undo journal
│   ├── plugin_loader.py & action_loader.py              # Auto-discovery & AST integrity checks
│   └── avatar.py, reactor_orb.py, viseme.py, wake_word.py, echo.py, hotkey.py
├── tests/                       # Phase & regression pytest/unittest suites (v2.0 Phases 1–7, C1–C4, Core)
└── config/                      # API keys, TLS certs, biometric vault & integrity.sig (`80` files)
```

---

## 🔒 Security, Privacy & Data Confidentiality

As detailed in the **Security Philosophy**, PAI enforces absolute data confidentiality:

- **Zero Remote Telemetry:** PAI communicates strictly with official Google Gemini API endpoints during an active live session. No third-party servers, tracking beacons, or telemetry aggregators exist.
- **Local Credentials & Memory:** Personal memories (`memory/long_term.json`) and API keys (`config/api_keys.json`) are stored solely on your hard drive and ignored by Git.
- **Encrypted Local Pairing:** The companion mobile dashboard uses on-device self-signed TLS certificates (`config/certs/`), securing traffic across your local Wi-Fi.
- **Human-in-the-Loop Safeguards:** Destructive OS commands (system shutdown, reboot, network disconnection) cannot be triggered autonomously by the language model; they mandate an interactive human click on the HUD confirmation banner.

---

## 🆕 Recent Updates (Biometrics, Wake Engine & HUD)

> Additions below document recent capabilities added to the active build without changing prior documentation above.

### 🛡️ 3D Face Recognition & Passive Voice Biometrics (`core/biometrics.py`, `core/security.py`)

- **3D Face Recognition with Depth/Liveness Verification:** Uses MediaPipe `FaceLandmarker` (478 3D landmarks) to extract and align 3D facial embeddings (`Face3DSession`, `extract_3d_face_embedding`, `match_3d_face`) with live HUD camera scan overlays (`draw_3d_scan_overlay`).
- **Passive (Text-Independent) Creator Voice Biometrics:** Continuously verifies the Creator's voiceprint from natural conversation (`PassiveVoiceMonitor`, MFCC / spectral / prosodic embeddings via `extract_voice_embedding` & `match_creator_voice`) without requiring a special enrollment passphrase during normal chat.
- **Dual-Tier Security Policy (`SecurityManager`):**
  - **Normal User** *(3D Face only)*: Permitted lower-priority tasks (`web_search`, `weather_report`, `get_location`, `video_player`, `youtube_video`, `flight_finder`, `reminder`, `system_status`, `security_status`, `open_app`, `screen_process`, `close_camera`, `recall_memory`).
  - **Creator** *(3D Face + Passive Voice)*: Full system privileges including `file_controller`, `file_processor`, `computer_settings`, `computer_control`, `desktop_control`, `browser_control`, `send_message`, `dev_agent`, `code_helper`, `game_updater`, `manage_monitor`, `save_memory`, `undo`, and `shutdown_pai` (unknown tools and third-party plugins default to Creator-only).
- **Local-Only Biometric Persistence:** Enrolled face and voice profiles are stored strictly on disk under `config/biometrics/profiles.json` (git-ignored) and managed inside **`⚙ SETUP → 🛡 SECURITY`** (enroll/rescan 3D face, enroll Creator voice, delete normal users, or clear Creator biometrics).
- **Startup Camera Verification:** When profiles are enrolled, PAI opens the camera on launch to verify Creator vs Normal User before starting the live session.

### 🎙️ Role-Based Local Wake Engine — Phrase + Hand Claps (`core/wake_word.py`)

- **Dual Role Wake Triggers** *(100% local & offline on Windows via `System.Speech`, phrase and claps accepted in either order within an 8 s pairing window)*:
  - **Creator:** `"Hey PAI wake up"` + **2 hand claps** (re-verifies Creator 3D face when waking from Normal / `voice_mismatch` mode).
  - **Normal User:** `"Hey Prosenjit"` + **3 hand claps** (switches cleanly into Normal User mode).
- **Laptop-Mic Robustness & Noise Handling:**
  - Constrained phrase-only SAPI grammars (`creator` and `normal`, with competing `DictationGrammar` removed so room noise no longer hijacks wake phrases).
  - Local preprocessing pipeline (`_clean_speech_for_sapi`): DC removal, `120–4800 Hz` `scipy` bandpass filter, spectral subtraction from the quietest frames, silence/clap tail trimming, peak normalization, and clean boundary padding.
  - Asymmetric noise-floor tracking so steady fan noise does not push speech thresholds above normal voice levels.
  - Impulse-envelope hand-clap detection tuned for far-field peaks, room reverb, and high-frequency rolloff, while rejecting low-frequency thumps and sustained speech.
  - Offloaded asynchronous SAPI decoding (`WakeWordASR` thread) with a 256-chunk mic queue so clap timing never stalls while speech is decoded.
  - Unverified impulse candidates no longer mute speech syllables, and stdout `[Wake]` diagnostics report utterance duration, RMS, grammar, text, and confidence without cluttering the Activity Log.
- **Cleaner Session Logging & Reconnect Continuity (`main.py`):**
  - The startup wake instruction banner (`SYS: PAI online — sleeping...`) displays **once** per launch after verification rather than repeating on every reconnect.
  - Context-preserving reconnects (such as passive Creator voice verification) preserve the active awake state instead of forcing PAI back to sleep mid-conversation.

### 💠 UI Updates — 3D Gyroscopic Reactor Orb, Transparent HUD & Floating Desktop Widget (`core/reactor_orb.py`, `ui.py`)

| **3D Gyroscopic Sleep Cycle (Animated)** | **State-Reactive Orb Palette** |
| :---: | :---: |
| ![PAI 3D Gyroscopic Reactor Orb](image/PAI_Orb_3D.gif) | ![PAI Reactor Orb States](image/PAI_Orb_States.png) |
| Continuous 16 s depth-sorted 3D transformation while `SLEEPING` (front → activation → coaxial separation → gyroscopic rotation → energy flow → convergence). | Smoothly converges front-facing when awake and follows live HUD theme & state colors (`SLEEPING`, `LISTENING`, `THINKING`, `SPEAKING`, `MUTED`). |

![PAI Floating Transparent Orb Widget](image/PAI_Orb_Widget.png)
*Floating always-on-top transparent `OrbWidget` preview over dark app, gradient wallpaper, sleep 3D, and light app backdrops.*

- **3D Gyroscopic P.A.I. Reactor Orb (`core/reactor_orb.py`):**
  - Pure software `QPainter` + `numpy` renderer (no GPU or OpenGL required) available alongside the holographic face via **`⚙ → HUD: REACTOR CORE`**.
  - Concentric front-facing layout featuring a custom vector kinetic **`P.A.I.`** wordmark (zero font-fallback risk), hairline center reticle, paired glowing energy rings, radial comb ticks, asymmetric segmented technical arcs, calibrated outer dial (144 fine white micro-ticks + 16 major accent ticks), outer dotted micro-segment ring, sweeping accent arc with traveling node, curved **`PAI // CORE 01`** micro-text, four diagonal `//` double-bar brackets, and halo motes.
  - **Sleep-Only 3D Transformation:** The full 16-second perspective-projected 3D gyroscopic cycle (front assembled → central activation → coaxial ring separation along a glowing diagonal energy axis → gyroscopic rotation & orbital energy flow → convergence → front reconstruction) plays while **`SLEEPING`**. Waking into `LISTENING`, `THINKING`, `PROCESSING`, `SPEAKING`, or `muted` smoothly converges the orb back to the exact front-facing assembled pose.
  - **Dynamic HUD Theme & State Colors:** Automatically tints the orb, glow halos, status label, and waveform bars to match the active state (`C.PRI` / HueWheel accent when `SLEEPING` or `READY`, emerald green for `LISTENING`, gold/amber for `THINKING`/`PROCESSING`, orange for `SPEAKING`, dimmed rose-red when `MUTED`).
- **Clear / Transparent Glass HUD (`ui.py`):**
  - Frameless `MainWindow` with per-pixel `WA_TranslucentBackground` transparency, fully transparent orb canvas (`alpha = 0` void), translucent glass side/header/footer/content panels, scoped `objectName` borders, draggable header bar (mouse & touch), double-click maximize, and compact header controls (`❐` Widget, `—` Minimize, `□` Maximize/Restore, `✕` Close).
- **Floating Always-On-Top Desktop `OrbWidget` (`ui.py`, `main.py`):**
  - Transparent mini orb (`220 × 248 px`) with a high-contrast status/task pill and an invisible `1/255` alpha hit-test disc + touch events so clicking, touching, or dragging anywhere on the orb works on Windows layered windows.
  - Automatically floats on top when PAI operates Windows/desktop tools (`open_app`, `browser_control`, `computer_control`, `computer_settings`, `desktop`, `code_helper`, `dev_agent`, `file_controller`, `youtube_video`, `game_updater`, `send_message`, and `screen_process` screen scans) or when the main window is minimized.
  - Double-click (or hover the top-right `⤢` button) to restore the full HUD; right-click for `Open P.A.I. HUD`, `Mute/Unmute Mic`, `Interrupt`, or `Hide Widget`.

### 🔌 New Plugin & Module Additions

- **`plugins/gods_eye_view.py` (`plugins/GODS_EYE_VIEW.md`):** Auto-discovered plugin to launch, check status, and stop the optional local God's Eye View viewer (`vendor/gods-eye-view/`, git-ignored).
- **`plugins/gmail_reply.py` & `plugins/whatsapp_reply.py` (`core/auto_reply.py`, `core/gmail_channel.py`, `core/whatsapp_channel.py`):** Approval-gated auto-reply pipeline for Gmail (scoped `gmail.modify` + `gmail.send` OAuth, threaded `Re:`/`In-Reply-To`/`References` headers) and WhatsApp Web via dedicated desktop Playwright profile (`config/whatsapp_web/pai-whatsapp` — no Business API or business phone number). Includes pure-rule pre-LLM filtering (allowlist, `no-reply` ignore, OTP/password `notify_only`, midnight-wrapping quiet hours, redacted audit log, persistent dedupe), HUD `DraftConfirmBanner` (`CONFIRM SEND / EDIT / CANCEL`, 180s auto-cancel), dramatic P.A.I. Christmas Protocol lines, and live recipient header/sender verification.
  - **Operational Risks & Safeguards:** Gmail OAuth refresh tokens can expire or be revoked if unverified (re-authorize via `gmail_reply connect_oauth`); WhatsApp Web DOM selectors can shift when WhatsApp updates its web client (header verification aborts sends safely on mismatch instead of sending to the wrong chat); rapid automated bulk replies on personal WhatsApp/Gmail risk account throttling or bans, which human-in-the-loop HUD confirmation and human typing/reply pacing are designed to mitigate.
- **`core/startup_sfx.py` (`sound/*.wav`):** Asynchronous audio feedback for wakeup (`wake_sfx.wav`), app launch (`open_app_sfx.wav`), user task engagement (`task_sfx.wav`), active 3D face scanning loop (`face_scan_sfx.wav`), and Dev Mode activation/deactivation (`dev_mode_sfx.wav` / `dev_mode_off_sfx.wav`).
- **`core/reactor_orb.py`:** Dedicated 3D gyroscopic reactor orb renderer module.
- **`core/biometrics.py`:** 3D MediaPipe FaceLandmarker + passive MFCC/spectral voice biometric engines.
- **`core/security.py`:** Dual-tier Creator / Normal User session policy and tool access manager.

---

## 🎨 Visual Intelligence Engine Changelog (Zero-Cost Dual-GPU)

> Every phase/step below logs **what changed**, **why**, and **actual bugs/errors encountered & how they were fixed**.

### Phase 0 — Repository Audit & Baseline Gate

- **What was audited:** Inspected `main.py`, `ui.py`, `dashboard/server.py`, `core/`, `actions/`, `tests/`, and local HP Omen hardware (`NVIDIA GeForce RTX 5050 Laptop GPU`, `8151 MiB` VRAM, `24280 MiB` RAM, Driver `621.47`, CUDA UMD `13.5`).
- **Why:** Map real seams before touching working modules or downloading models; reconcile Zero-Cost Dual-GPU local requirements against the Master Engineering Directive (`ZERO_COST_MODE=True` strictly enforced; ComfyUI + SDXL 1.0 on HP Omen, Qwen2.5-VL 3B + SAM 2.1 small + Stable Fast 3D / TripoSR + Blender planned for Lenovo Legion 5i).
- **Problems / Bugs Encountered & Fixes:**
  1. **5 Errors in `tests/test_wake_fix.py` (`AttributeError: 'function' object has no attribute 'attach_voice_hooks'` at `main.py:737`):** `_DummyUI.__getattr__` returned a plain function for `_new_year`, which lacked `.attach_voice_hooks`. **Fix:** Guarded `main.py:737` with `hasattr(_ny, "attach_voice_hooks")`.
  2. **1 Failure in `tests/test_wake_fix.py` (`'okay I think so'` triggered `'creator'` wake):** Windows SAPI forced `"okay I think so"` onto `"ok pai"` (`conf=0.65`) because conversational phrases were missing from `$cIgnore`. **Fix:** Added `"okay I think so"` and `"I think so"` to `$cIgnore` in `core/wake_word.py`.
  - **Result after fix:** `43/43` existing unit tests pass (`OK`).

### Phase 1 — Infrastructure, `ZERO_COST_MODE`, Resource Manager & Distributed Worker Protocol

- **What changed / added:**
  - `PAI/docker-compose.visual.yml` — local-only `127.0.0.1` `postgres:16-alpine` (`5432`) & `redis:7-alpine` (`6379`).
  - `PAI/alembic.ini` & `PAI/visual_engine/db/` (`models.py`, `session.py`, `migrations/versions/20261231_0001_initial_visual_schema.py`) — migrated all 9 tables (`visual_nodes`, `visual_jobs`, `visual_job_attempts`, `visual_assets`, `visual_asset_versions`, `visual_prompts`, `visual_asset_relations`, `visual_model_registry`, `visual_usage`).
  - `PAI/visual_engine/config.py` — hard `ZERO_COST_MODE=True` guard (`ZeroCostViolationError` blocking paid/non-LAN providers) + local `PaiProjects/VisualAssets` disk separation + HMAC node secret (`config/visual_node_secret.key`).
  - `PAI/visual_engine/hardware.py` — `HardwareProbe` (NVML `ctypes` + `nvidia-ml-py` + `psutil` + `torch.cuda`), `max_single_node_vram_mb` (strictly prevents pooling dual 8 GB GPUs), and `GpuExecutionManager` (exclusive per-node GPU lock, unload hooks, OOM detection & profile downgrade retry).
  - `PAI/visual_engine/queue/broker.py`, `PAI/visual_engine/nodes/{auth.py,assets.py,router.py}`, `PAI/visual_engine/permissions.py` — Redis queues, leases, cancellation, stale-node disconnect recovery, HMAC-SHA256 node authentication, SHA-256 asset transfer, `/ws/visual`, granular permissions integrated in `core/security.py`, and FastAPI router mounted in `dashboard/server.py` (with `security_manager` passed from `main.py`).
  - `PAI/visual_worker/worker_app.py` — standalone FastAPI secondary worker skeleton for Lenovo Legion 5i with registration, heartbeat, polling, and exponential-backoff reconnection.
  - `PAI/tests/test_visual_phase1.py` — 7 integration tests against live PostgreSQL, Redis, FastAPI, and `HardwareProbe`.
- **Why:** Establish zero-cost policy enforcement, independent 8 GB GPU scheduling, persistent job tracking, and resilient dual-node communication before running heavy AI models.
- **Problems / Bugs Encountered & Fixes:**
  1. **Docker Desktop exited immediately after `Docker Desktop.exe` returned:** `Docker Desktop.exe` forks `com.docker.backend.exe` and exits, causing Windows job cleanup to kill the backend. **Fix:** Kept the Docker backend alive as a managed background daemon before running `docker compose up -d --wait`.
  2. **`ZERO_COST_MODE` blocked FastAPI `TestClient` host `http://testserver`:** `assert_zero_cost` strictly blocks non-loopback/non-LAN hosts. **Fix:** Kept the strict security guard intact and configured the worker test to target `http://127.0.0.1:8000`.
  3. **`pynvml` `FutureWarning` noise:** Replaced direct runtime dependency on deprecated `pynvml` in `hardware.py` with direct `ctypes` NVML (`nvml.dll`) probing first and warning-filtered fallback.
  - **Verification:** `7/7` Phase 1 pytest tests + `50/50` full `unittest` suite passed.

### Phase 2 (In Progress) — ComfyUI, PyTorch `cu128`, SDXL 1.0 & Image Pipeline

- **What changed / added so far:**
  - Cloned ComfyUI into `D:\PAI_VisualModels\ComfyUI` (isolated venv `D:\PAI_VisualModels\ComfyUI\.venv`, off OneDrive on `D:` with `173.3 GB` free) and installed `torch==2.11.0+cu128`, `torchvision`, `torchaudio` (`CUDA True` verified on `NVIDIA GeForce RTX 5050 Laptop GPU`).
  - `PAI/visual_engine/prompts.py` — local Ollama prompt-intent classifier/enhancer that preserves user artistic intent and strips unsolicited neon/wireframe styles.
  - `PAI/visual_engine/providers/comfyui.py` — ComfyUI HTTP/WS provider (`text_to_image`, `image_to_image`, `inpaint`, `outpaint`, `upscale`, local ONNX `bg_remove`, `/free` unload, `/interrupt` cancel).
  - `PAI/visual_engine/workers/primary_worker.py` — HP Omen worker managing ComfyUI startup, exclusive GPU mutex, OOM retry, preview-first draft asset status, and versioned asset history/lineage.
  - `PAI/visual_engine/nodes/{assets.py,router.py}` & `PAI/dashboard/server.py` — added `/api/visual/images/{generate,edit,inpaint,outpaint,remove-bg,upscale}`, `/api/visual/assets`, `/history`, `/promote`, and live primary worker startup inside `DashboardServer.serve()`.
  - `PAI/core/holo_3d_viewer.py` & `PAI/actions/holo_studio.py` (`v2.1.0`) — removed forced cyan neon/wireframe prompt wrapping and removed procedural hologram from the default generation path (kept strictly opt-in under `renderer='procedural_tech'`).
  - `PAI/visual_engine/models_download.py` & `PAI/tests/test_visual_phase2.py` — resumable open-weight model downloader (`sdxl_vae.safetensors` 334.6 MB and `RealESRGAN_x4plus.pth` 67.0 MB completed; `sd_xl_base_1.0.safetensors` downloading) and Phase 2 test suite (`2/2` policy tests passed).
- **Problems / Bugs Encountered & Fixes:**
  1. **RTX 5050 Blackwell (`sm_120`) requires CUDA 12.8+:** Installed PyTorch `2.11.0+cu128` specifically from `cu128` index and verified `torch.cuda.is_available() == True`.
  2. **Low free system RAM (`664–890 MB` free out of `24.28 GB` under WSL2 + desktop load):** Kept ComfyUI & models isolated on `D:`, added `/free` VRAM/RAM eviction after every job, added automatic OOM downgrade retries, and flagged `FLUX.1-schnell Q4` CPU offload as experimental pending RAM headroom.
  3. **`pip install rembg` omitted `onnxruntime` runtime backend:** Observed from pip dependency output that `rembg` treats `onnxruntime` as an optional extra; added explicit `onnxruntime` installation inside `ComfyUI\.venv` and pinned `U2NET_HOME` to `D:\PAI_VisualModels\ComfyUI\models\rembg`.
  4. **PyPI CDN stall on `comfyui-workflow-templates-media-*` (>500 MB UI sample gallery wheels):** `comfyui-workflow-templates-media-api` throttled at ~144 KB/s and stalled `pip`. Verified in `ComfyUI/app/frontend_management.py` that workflow templates are optional UI samples (`try/except ImportError`), so installed all core ComfyUI runtime dependencies + `onnxruntime` cleanly and skipped the multi-hundred-MB sample media subpackages.
  5. **ComfyUI rejected `--normalvram` CLI flag (`unrecognized arguments: --normalvram`):** Current ComfyUI uses dynamic VRAM management by default without `--normalvram`. **Fix:** Updated `visual_engine/workers/primary_worker.py` to launch ComfyUI with `--listen 127.0.0.1 --port 8188 --disable-auto-launch`.
  6. **ComfyUI `0.50.0` V3 `COMBO` schema broke upscaler discovery (`list_upscalers() == []`):** `/object_info/UpscaleModelLoader` returned `['COMBO', {'multiselect': False, 'options': ['RealESRGAN_x4plus.pth']}]` instead of flat `[[...]]`, silently skipping `RealESRGAN_x4plus` in tests. **Fix:** Extended `ComfyUIImageProvider._object_choices` in `visual_engine/providers/comfyui.py` to parse V3 `COMBO` option dicts, switched `health()` to `/api/system_stats` to clear deprecation warnings, and made `test_visual_phase2.py` require non-empty `upscale_models`.
  7. **`rembg 2.0.100` defaults to `bria-rmbg-2.0.onnx` (977 MB, ~9.88 GB peak commit RAM) while metadata reported `rembg-u2net`:** Pre-warming `rembg` pulled `bria-rmbg-2.0.onnx` into `D:\PAI_VisualModels\ComfyUI\models\rembg` and spiked host memory during first session compilation. **Fix:** Updated `_run_bg_remove_local` in `visual_engine/providers/comfyui.py` to detect active `bria-rmbg.onnx` vs `u2net.onnx` dynamically and record accurate `model_id` metadata (`rembg-bria-2.0`).
  8. **Ollama prompt optimizer fell back (`optimizer_model=None`) under cold-load timeout & unvalidated model names:** Cold-loading `llama3:latest` (~7.5 s) plus 180-token generation exceeded `timeout_s=12.0` and markdown wrappers risked JSON extraction misses. **Fix:** Updated `visual_engine/prompts.py` to validate `llm_model` against `/api/tags`, enable Ollama `"format": "json"`, set `num_predict=140`, and increase `timeout_s` to `30.0` (verified `optimizer_model='llama3:latest'`, `keep_alive=0`).
  9. **Temporary ComfyUI worker folder leak + duplicate `finally:` syntax catch:** Replaced per-file cleanup only with `shutil.rmtree(out_tmp, ignore_errors=True)` in `visual_engine/workers/primary_worker.py` (fixing an initial duplicate `finally:` block caught before test run).
  10. **RTX 5050 (`sm_120` Blackwell) `cu128` warning & `FLUX.1-schnell Q4` RAM ceiling:** ComfyUI `0.50.0` warns that PyTorch `2.11.0+cu128` runs slower than `cu130` on `sm_120`, though measured SDXL 1.0 performance is already strong (`7.9–10.2 s` warm `768x768` at 14 steps, `5706 MB` peak VRAM, `394 MB` after `/free`). `FLUX.1-schnell Q4` (~10–12 GB CPU offload footprint) remains gated behind strict RAM pre-flight checks because active desktop host free RAM averages `~1.8–9.1 GB / 24.3 GB`.
- **Phase 2 Verified Live RTX 5050 Metrics (`pytest -s -v tests/test_visual_phase2.py`, 3/3 passed in 138.94 s):**
  - `text_to_image` (`sd_xl_base_1.0.safetensors`, `768x768`, 14 steps): `5706 MB` peak VRAM, `394 MB` post-`/free`, `7,937 ms` (warm) / `28,875 ms` (cold).
  - `image_to_image` refinement + version history (`v1` -> `v2` + `/promote`): `5704 MB` peak VRAM, `7,655–9,640 ms`.
  - `inpaint` masked edit: `5704 MB` peak VRAM, `9,922–10,405 ms`.
  - `outpaint` (`ImagePadForOutpaint` `+256 px` width -> `1024x768`): `5290 MB` peak VRAM, `394 MB` post-`/free`, `11,219 ms`.
  - `bg_remove` (`rembg-bria-2.0` RGBA cutout + alpha mask): `16,328–20,672 ms`.
  - `upscale` (`RealESRGAN_x4plus.pth`, `768x768 -> 3072x3072`): `458 MB` peak VRAM, `394 MB` post-`/free`, `5,687 ms`.
  - `core.holo_3d_viewer.generate_holo_image(...)`: confirmed real `1024x1024` SDXL output by default (no forced neon wireframe); `_synthesize_procedural_hologram` preserved strictly opt-in (`renderer="procedural_tech"`).
  - Full regression suite (`python -m unittest discover -s tests -v`): **53 tests ran and passed (`OK`)** in `154.547 s` (core P.A.I. + Phase 1 distributed infra + Phase 2 live RTX 5050 GPU suite); `ActionRegistry` loaded all **23** actions including `holo_studio v2.1.0`.

### 🚀 Futuristic Update (Phase 3 — Qwen2.5-VL 3B, SAM 2.1 Small & Secondary Worker Readiness)
- **What Changed & Why (Secondary Device Untouched by Request):**
  - Designated Visual Engine Phase 3 as **`Futuristic Update`** (`VISUAL_ENGINE_RELEASE = "Futuristic Update"` in `visual_engine/config.py`, exposed on `/api/visual/health` and worker `/health`), keeping HP Omen autonomous via local vision/segmentation fallback until you choose to run the secondary script on Lenovo Legion 5i (`RTX 3050 8 GB`).
  - Added `PAI/visual_engine/providers/vision_qwen.py` (`QwenVLUnderstandProvider` wrapping local Ollama `qwen2.5vl:3b` quantized `3.2 GB`, JSON output, `keep_alive: 0` memory release).
  - Added `PAI/visual_engine/providers/sam2.py` (`SAM2SegmentProvider` running official `sam2==1.1.0` with `sam2.1_hiera_small.pt` (`184.4 MB`) + `sam2.1_hiera_s.yaml` inside isolated `D:\PAI_VisualModels\worker_venv`; generates binary mask PNGs, RGBA cutouts, bbox overlay PNG, peak CUDA memory telemetry, and explicit `scope="2d_mask_only"` / `has_3d_decomposition=False`).
  - Added `PAI/visual_engine/workers/vision_tasks.py` sharing unified `understand` & `segment` execution logic across `PrimaryImageWorker` (local RTX 5050 serialized fallback via `GpuExecutionManager`) and `SecondaryWorkerClient` (`PAI/visual_worker/worker_app.py`).
  - Added `POST /api/visual/understand` (`VISUAL_ANALYZE`), `POST /api/visual/segment` (`VISUAL_SEGMENT`), and extended `POST /api/assets/upload` in `visual_engine/nodes/router.py` to persist cross-node `parent_asset_id`, `relation_type="segmented_from"`, `width`, `height`, and `metadata_json`.
  - Added turnkey Lenovo installer/launcher [visual_worker/setup_lenovo.ps1](PAI/visual_worker/setup_lenovo.ps1) and updated [visual_worker/requirements-worker.txt](PAI/visual_worker/requirements-worker.txt) & `visual_engine/models_download.py` (`sam21_small`, `sam21_small_cfg`).
- **Bugs, Errors Encountered & How Fixed:**
  1. **`sam2==1.1.0` PyPI sdist attempts MSVC/NVCC C++ extension compilation on Windows:** Checked PyPI metadata (`sdist` only) before installing; set `$env:SAM2_BUILD_CUDA = "0"` and `pip install --no-build-isolation sam2==1.1.0` inside `D:\PAI_VisualModels\worker_venv` (`torch==2.11.0+cu128` cached from Phase 2, zero wheel re-download) so pure-PyTorch CUDA SAM 2.1 builds cleanly without MSVC.
  2. **Host Ollama `0.32.9` logged CPU inference (`total_vram="0 B"`) during `ollama serve` on `RTX 5050 sm_120`:** Verified honestly in `task-742`/`task-781` logs that `qwen2.5vl:3b` ran accurate CPU inference (`44.1–46.7 s`, `392 MB` baseline VRAM) on this `sm_120` Blackwell host without crashing; Lenovo Legion 5i (`RTX 3050 sm_86` Ampere) supports standard Ollama CUDA acceleration when paired later.
  3. **SAM 2.1 automatic mask generator ranked large wall planks above foreground objects (`area * iou`):** Visual inspection of `task-748` overlays caught that large flat background regions crowded out foreground mugs/apples under `max_masks=6`. **Fix:** Updated mask sort key in `visual_engine/providers/sam2.py` to clamp area normalization at `12%` (`predicted_iou * stability_score * min(area_ratio, 0.12)`).
  4. **Secondary worker `result_summary_json` showed `duration_ms=None, vram_peak_mb=None` + subprocess SAM 2 CUDA peak masked as `0 MB`:** Updated `SecondaryWorkerClient.poll_and_execute_once` in `PAI/visual_worker/worker_app.py` to propagate `max(metrics.vram_peak_used_mb, res_dict['cuda_peak_mb'])` and `duration_ms` into both `JobCompleteBody` and `result_summary_json`.
  5. **Postgres startup race right after Docker container restart (`FATAL: the database system is starting up`):** Added `pg_isready` readiness check before running DB cleanup/pytest after host restarts.
- **Futuristic Update Verified Metrics (`tests/test_visual_phase3.py`):**
  - `Qwen2.5-VL 3B` (`/api/visual/understand`): `44,108–46,702 ms` (CPU fallback on host Ollama `0.32.9`), accurately extracted objects (`['red mug', 'green apple', 'stack of white books']`).
  - `SAM 2.1 small` auto-segmentation (`10` masks): `1,921 MB` peak CUDA VRAM on RTX 5050, unloaded to `392 MB`, `10,905 ms`; prompted point+box via `SecondaryWorkerClient` HTTP+HMAC transfer: `529 MB` peak CUDA VRAM, `6,202 ms`, verified `segmented_from` Postgres lineage and transparent RGBA cutout.

### Phase 4 — Zero-Cost 3D Reconstruction, Headless Blender Mesh Pipeline & Offline Three.js Workspace (HP Omen + Lenovo Turnkey)
- **What Changed & Why:**
  - Implemented [`visual_engine/providers/recon_3d.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/providers/recon_3d.py) (`ZeroCost3DReconProvider`), adding pre-flight gating/compiler checks for `stabilityai/stable-fast-3d` (`SF3D`) and genuine local CUDA `stabilityai/TripoSR` reconstruction in `D:\PAI_VisualModels\worker_venv` (`ZERO_COST_MODE=True`, explicit `has_rigging=False`, `has_semantic_decomposition=False`, `decomposition_method="geometric_connected_islands_only"`).
  - Implemented [`visual_engine/providers/blender_proc.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/providers/blender_proc.py) (`BlenderMeshProcessor`) driving portable **Blender 4.3.2** (`D:\PAI_VisualModels\Blender\blender.exe`) headlessly for mesh validation (watertightness, non-manifold/boundary/degenerate counts), bounding-box normalization, connected geometric island separation, PBR vertex-color material binding (`PAI_VertexColor_PBR`), decimation, and `.glb`/`.obj`/`.stl` export.
  - Added [`visual_engine/workers/mesh_tasks.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/workers/mesh_tasks.py), updated [`visual_engine/workers/primary_worker.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/workers/primary_worker.py) (`mesh_3d` / `mesh_proc` fallback support), [`visual_worker/worker_app.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_worker/worker_app.py), [`visual_worker/requirements-worker.txt`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_worker/requirements-worker.txt), and [`visual_worker/setup_lenovo.ps1`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_worker/setup_lenovo.ps1) (keeping the Lenovo Legion 5i secondary device untouched until setup script execution).
  - Updated [`visual_engine/config.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/config.py) and [`visual_engine/models_download.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/models_download.py) with Blender/TripoSR/SF3D paths, download specs, and header-based `HF_TOKEN` support.
  - Added 3D & offline workspace routes in [`visual_engine/nodes/router.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/nodes/router.py): `POST /api/visual/3d/reconstruct`, `POST /api/visual/3d/process`, `POST /api/visual/3d/export`, `GET /api/visual/3d/hierarchy/{asset_id}`, `GET /visual`, and `GET /visual-static/{file_path:path}` (strict traversal checks + `application/javascript` MIME).
  - Built the 100% offline **Three.js `0.188.0`** Visual Workspace ([`dashboard/static/visual_workspace/index.html`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/dashboard/static/visual_workspace/index.html), [`dashboard/static/visual_workspace/workspace.js`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/dashboard/static/visual_workspace/workspace.js), and vendored ES modules under `dashboard/static/visual_workspace/vendor/`) with zero external CDNs, mesh hierarchy visibility toggles, and GLB/OBJ/STL exports, plus verification suite [`tests/test_visual_phase4.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/tests/test_visual_phase4.py).
- **Problems, Bugs & Honest Hardware/Upstream Findings Resolved:**
  1. *Stable Fast 3D Gated Weights & Missing MSVC Build Tools:* Probing `stabilityai/stable-fast-3d` returned `401` (`GATED: auto`, no `HF_TOKEN`), and upstream `sf3d/system.py` requires MSVC `cl.exe` (`vswhere.exe` found no VS Build Tools) to compile `./texture_baker/` and `./uv_unwrapper/`. **Fix:** Implemented pre-flight gating/compiler readiness checks in `ZeroCost3DReconProvider` and automatic honest fallback to ungated MIT `stabilityai/TripoSR` (`1677.2 MB` checkpoint).
  2. *Missing `torchmcubes` Windows Wheel (`triposr` -> `PyMCubes` Axis Mismatch):* `TripoSR` calls `torchmcubes` (which lacks prebuilt Windows wheels) and permutes marching cubes output via `v_pos[..., [2, 1, 0]]` expecting `[z, y, x]`, whereas `PyMCubes.marching_cubes(vol)` returns `[x, y, z]`. **Fix:** Injected an in-process `torchmcubes` compatibility shim backed by `PyMCubes==0.1.6` returning `v[:, [2, 1, 0]]`.
  3. *TripoSR Z-Up -> glTF Y-Up Orientation Inversion:* `TripoSR` exports in `(+X=back, +Y=right, +Z=up)` space, causing meshes to lie on their side in Three.js (`+Y_up`). **Fix:** Permuted vertex coordinates `[:, [1, 2, 0]]` (`det = +1`) during export so reconstructed objects stand upright across Blender and Three.js.
  4. *Headless Blender `180 s` Hang on Re-Imported glTF Split Vertices:* `export_scene.gltf` writes un-welded split per-corner vertices (`~3 * faces`), so re-importing and calling `bpy.ops.mesh.separate(type="LOOSE")` attempted to split `~131k` individual faces and timed out at `180 s`. **Fix:** Added `bmesh.ops.remove_doubles(..., dist=1e-6)` vertex welding on import, capped `separate_islands` to `1 < isl_cnt <= 24`, and shared a single `PAI_VertexColor_PBR_{cname}` material—reducing export/decimation to `3.81 s` standalone cleanly.
  5. *Orphan Redis Queue Head Aborting `claim_next_job` Across Combined Suites:* Tests or manual runs that deleted `VisualJob` DB rows without removing IDs from `visual:queue:cap:*` left phantom IDs at queue head; [`visual_engine/queue/broker.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/queue/broker.py) popped one missing ID, released the lease, and returned `None` instead of advancing to valid jobs behind it. **Fix:** Updated `RedisVisualBroker.claim_next_job` to discard stale/orphan/terminal queue entries and continue scanning candidate queues, added `purge_jobs_from_queues()`, and scrubbed test job IDs in `test_visual_phase1..4.py` `tearDownClass`.
  6. *Un-guarded Pre-Run Steps Leaving Jobs Stuck in `running`:* In [`visual_engine/workers/primary_worker.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/workers/primary_worker.py), `_resolve_source_path`, prompt prep, and `ensure_comfyui_running` sat outside the `try ... except fail_job` block while `poll_once()` swallowed exceptions silently. **Fix:** Moved all pre-run steps inside `try ... except fail_job` across all five execution handlers and logged tracebacks cleanly in `poll_once()`.
- **Verified Phase 4 RTX 5050 Metrics (`tests/test_visual_phase4.py` — `3/3 passed`, `110.69 s`; Combined Phases 1–4 `15/15 passed` in `567.59 s`):**
  - `SDXL -> TripoSR -> Blender` (`model=stabilityai/TripoSR`): `2,126 MB` peak VRAM, unloaded to `390 MB`, `86,000 ms`, `66,152` verts / `132,288` faces / `8` connected islands, `15,860,780 B` `.glb`.
  - Multi-format Blender decimation & export via `SecondaryWorkerClient` (`glb`, `obj`, `stl`): `4,011` verts / `8,006` faces / `8` mesh islands, `watertight=True`, `non_manifold_edges=0`, `has_armature=False`.

### Phase 5 — Visual Intelligence Orchestrator, Blender Exploded Views, Honest Rigify Inspection & Full Workspace Integration
- **What Changed & Why:**
  - Implemented [`visual_engine/orchestrator.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/orchestrator.py) (`VisualIntelligenceOrchestrator`) routing natural-language visual commands via local Ollama + deterministic classification across ComfyUI SDXL generation/editing, Qwen2.5-VL 3B understanding, SAM 2.1 segmentation, TripoSR/SF3D 3D reconstruction, Blender exploded-view/export, honest Rigify inspection, and explicit `procedural_tech` opt-in, while blocking paid/cloud providers under `ZERO_COST_MODE=True`.
  - Implemented [`visual_engine/providers/rigging.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/providers/rigging.py) (`BlenderRiggingInspector`) probing Blender `4.3.2`'s bundled `rigify` addon cleanly, inspecting genuine `ARMATURE` + vertex-group bone hierarchies, providing non-clinical structural/educational overlay inspection (`anatomical_clinical_accuracy=False`), and refusing fake automatic character rigging on static un-jointed scans with `UNSUPPORTED_AUTO_RIG_FOR_STATIC_SCAN`.
  - Extended [`visual_engine/providers/base.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/providers/base.py), [`visual_engine/providers/blender_proc.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/providers/blender_proc.py), [`visual_engine/workers/mesh_tasks.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/workers/mesh_tasks.py), [`visual_engine/workers/primary_worker.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/workers/primary_worker.py), [`visual_engine/queue/broker.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/queue/broker.py), [`visual_worker/worker_app.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_worker/worker_app.py), and [`visual_worker/setup_lenovo.ps1`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_worker/setup_lenovo.ps1) with radial `explode_islands` / `explode_factor` support and shared `rig_inspect` execution (`SecondaryWorkerClient` keeps secondary device setup turnkey-ready).
  - Added routes in [`visual_engine/nodes/router.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/nodes/router.py) (`POST /api/visual/orchestrate`, `POST /api/visual/3d/explode`, `POST /api/visual/3d/rig-inspect`).
  - Upgraded the 100% offline **Three.js `0.188.0`** workspace ([`dashboard/static/visual_workspace/index.html`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/dashboard/static/visual_workspace/index.html), [`dashboard/static/visual_workspace/workspace.js`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/dashboard/static/visual_workspace/workspace.js)) with a natural-language orchestrator bar, file upload, img2img denoise slider, 4x upscaling, interactive 2D brush inpaint + SAM 2.1 point/box canvas, 3D explode slider + Blender exploded export, `THREE.SkeletonHelper` bone inspection, and live job cancellation.
  - Added auto-discovered P.A.I. tool [`actions/visual_intelligence.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/visual_intelligence.py) (`v1.0.0`, `normal` tier with internal Creator checks), `open_workspace` in [`actions/holo_studio.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/holo_studio.py) & `WEB 3D STUDIO` button in [`core/holo_3d_viewer.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/holo_3d_viewer.py), passed `security_manager` via [`core/action_loader.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/action_loader.py), [`core/security.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/security.py), and [`main.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/main.py), plus verification suite [`tests/test_visual_phase5.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/tests/test_visual_phase5.py).
- **Problems, Bugs & Fixes:**
  1. *Blender 4.3.2 `addon_utils.enable("rigify")` `KeyError`:* Calling `addon_utils.enable('rigify')` headless raised `KeyError: 'key "rigify" not found'` inside `RigifyPreferences.get_instance()`. **Fix:** Used `bpy.ops.preferences.addon_enable(module="rigify")`, returning `RIGIFY_ENABLED=True`, `rigify_generate=True`, `human_metarig=True`.
  2. *Missing `import sys` in Embedded Blender Worker Script:* Updating imports inside `_BLENDER_WORKER_SCRIPT` in `blender_proc.py` accidentally omitted `import sys`, raising `NameError: name 'sys' is not defined` during exploded-view testing. **Fix:** Restored `import sys` at script top.
  3. *Orchestrator Heuristic Missing Trailing `"rig"` & One-Shot Tool Polling Stalling Behind Stopped Secondary Worker:* `_classify_heuristic` matched `"rig "` (trailing space) and `visual_intelligence` only polled `PrimaryImageWorker` once at `0.8 s`. **Fix:** Switched to `\b(rig|auto[- ]?rig|rigging|skeleton|armature|rigify|bones)\b` regex and had `visual_intelligence` continuously poll `PrimaryImageWorker.poll_once()` while `status == "queued"`.
- **Verified Phase 5 Metrics (`tests/test_visual_phase5.py` — `3/3 passed`, `141.96 s`; Combined Phases 1–5 `18/18 passed` in `586.52 s`):**
  - Headless Blender Rigify & Genuine Rig GLB: `rigify=True`, verified `spine -> head` bone hierarchy + vertex groups, verified radial `explode_factor=0.9/1.0`, and verified explicit `UNSUPPORTED_AUTO_RIG_FOR_STATIC_SCAN` refusal through `SecondaryWorkerClient`.
  - Live RTX 5050 Orchestration (`SDXL -> TripoSR -> Blender Explode -> Rigify Inspect -> visual_intelligence` tool): `sdxl_vram=5,704 MB`, `triposr_vram=2,126 MB`, `24` active discovered actions (`PG_ASSETS=0`, `PG_JOBS=0`, `QUEUES=[]`, `LOCKS=[]`).

### Phase 6 — Security Hardening, Stress Testing, HMAC Integrity Signing & 10-Point Acceptance Validation
- **What Changed & Why:**
  - Added guarded asset deletion [`LocalAssetStore.delete_asset`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/nodes/assets.py) and `DELETE /api/visual/assets/{asset_id}` in [`visual_engine/nodes/router.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/nodes/router.py), enforcing Creator biometric tier (`VISUAL_DELETE`) plus explicit `?confirm=true` confirmation (`409` otherwise) and path-safe binary purging under `storage_root`.
  - Created [`tests/test_visual_phase6.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/tests/test_visual_phase6.py) stress-testing concurrent GPU mutex exclusion, automatic `HIGH -> BALANCED -> LOW_VRAM` OOM downgrade + model unload, all `10` granular visual permissions across all `6` security modes, HMAC anti-replay/tamper checks, path-traversal blocks, mid-queue job cancellation, secondary disconnect reclaim -> primary recovery -> reconnect, and all 10 Zero-Cost Dual-GPU acceptance criteria.
  - Signed P.A.I.'s runtime HMAC-SHA256 module integrity manifest via [`core/security_vault.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/security_vault.py) (`66` tracked core/action files into `PAI/config/biometrics/integrity.sig`, verified `status: ok`).
- **Problems, Bugs & Fixes:**
  1. *Unimplemented `VISUAL_DELETE` Route & Integrity Path Correction:* Inspection before Phase 6 edits revealed `VISUAL_DELETE` existed in `permissions.py` without a concrete store/API delete route, and `SecurityVault` stores its manifest at `PAI/config/biometrics/integrity.sig` (already keyed via DPAPI `.vault.key`). **Fix:** Implemented `delete_asset(..., purge_files=True)` + `DELETE /api/visual/assets/{asset_id}?confirm=true` and signed `PAI/config/biometrics/integrity.sig` after final Python edits.
- **Verified Release Acceptance Suite (`tests/test_visual_phase1..6.py` — `21/21 passed`, `978.67 s`):**
  - All 10 Zero-Cost Acceptance Criteria verified live on HP Omen (`RTX 5050 8 GB`): `SDXL` (`5,704 MB` peak), `img2img` + `remove-bg` + `RealESRGAN 4x` + `outpaint`, `SAM 2.1 small` (`1,922 MB` CUDA auto / `529 MB` prompted), `Qwen2.5-VL 3B`, `TripoSR` (`2,126 MB` peak) + `Blender 4.3.2` `.glb`/`.obj`/`.stl` + Rigify honesty, offline Three.js `/visual`, HMAC secondary worker delegation, job cancel, unpooled single-node `8 GB` enforcement, secondary disconnect recovery, `SecurityVault` status `ok`, and clean DB/Redis/disk (`PG_ASSETS=0`, `PG_JOBS=0`, `QUEUES=[]`, `LOCKS=[]`).

---

## 🧠 Project Sovereign Mind — Cognitive Evolution Changelog

### Phase C1 — Perpetual Cognition & Emotional Partnership
- **What Changed & Why:**
  - Created [`cognitive_engine/__init__.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/__init__.py) and [`cognitive_engine/cognition/__init__.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/cognition/__init__.py) as the modular package boundary for Phases C1–C4 (`COGNITIVE_ENGINE_VERSION = "1.0.0"`).
  - Created [`cognitive_engine/cognition/models.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/cognition/models.py) with an isolated SQLAlchemy `CognitiveBase` (`cognitive_episodes`, `cognitive_working_state`) and `ensure_cognitive_tables()` so existing `visual_engine` Alembic migrations remain untouched.
  - Created [`cognitive_engine/cognition/episodic_memory.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/cognition/episodic_memory.py): hybrid `scikit-learn` `TfidfVectorizer(ngram_range=(1, 2), max_features=4096)` + cosine similarity + lexical token overlap + exponential recency decay search (`0.62 * cosine + 0.28 * overlap + 0.10 * recency`), JSON atomic persistence (`memory/episodes.json`, `memory/working_context.json`), PostgreSQL sync, automatic active-goal extraction (`pin_goal` / `complete_goal`), and biometric privacy filtering (`_CREATOR_VISIBLE_MODES = {"creator", "creator_pending_voice", "unconfigured"}`).
  - Created [`cognitive_engine/cognition/empathy.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/cognition/empathy.py) (`EmpathyState`, `EmpathyTracker`): Exponential Moving Average (`alpha = 0.35`) stress/warmth/energy state persisted across restarts, late-night fatigue awareness, adaptive support posture (`gentle_deescalation`, `calm_supportive`, `focused_collaborative`, `energized_celebratory`, `steady_warmth`), `proactive_cooldown_mult` modulation, and prompt guidance synthesis.
  - Created [`cognitive_engine/cognition/cognition_service.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/cognition/cognition_service.py) (`PerpetualCognitionService`, `get_cognition_service()`) combining episodic recall, working-state continuity, and empathy posture into a unified API.
  - Created [`actions/cognition_control.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/cognition_control.py) (`TOOL` `v1.0.0`, `normal` tier: `status`, `recall`, `empathy`, `pin_goal`, `complete_goal` — with biometric filtering preventing non-creator disclosure of private episodes/goals).
  - Updated [`core/emotion.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/emotion.py) (`EmotionEngine.smooth_shift`), [`actions/proactive.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/proactive.py) (`cooldown_multiplier`, `empathy_context`), [`memory/memory_manager.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/memory/memory_manager.py) (`hybrid_search_memory`), [`core/security.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/security.py) (`NORMAL_USER_TOOLS` registration for `cognition_control`), and [`main.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/main.py) (reconnect-resilient context injection in `_build_config()` / `_build_offline_system_prompt()`, live turn recording + smooth emotion shifting in `turn_complete`, hybrid `recall_memory`, and empathy-modulated `_run_proactive_mode()`).
  - Created [`tests/test_cognitive_c1.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/tests/test_cognitive_c1.py) and re-signed [`PAI/config/biometrics/integrity.sig`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/config/biometrics/integrity.sig) (`67` tracked modules via `SecurityVault`, `status: ok`).
- **Problems, Bugs & Fixes:**
  1. *`TfidfVectorizer` Stop-Word Pruning Risk on Short Queries:* Default English stop-word lists can empty vocabulary on compact technical phrases or single-episode bootstraps. **Fix:** Fitted `TfidfVectorizer(ngram_range=(1, 2), max_features=4096)` directly with `ValueError` guard + lexical token overlap and recency blend.
  2. *`LiveConnectConfig` Attribute Inspection Bug (`TypeError: 'LiveConnectConfig' object is not subscriptable`):* Initial reconnect test indexed `pai._build_config()["system_instruction"]`, whereas `google.genai.types.LiveConnectConfig` exposes `.system_instruction` as an attribute. **Fix:** Updated `tests/test_cognitive_c1.py` to read `.system_instruction` (string or `Content.parts`) and also assert `_build_offline_system_prompt()` continuity.
  3. *PostgreSQL `CognitiveWorkingState` Row Cleanup Mismatch in Test Teardown:* Teardown initially checked `CognitiveWorkingState` row `"active"` / `payload_json`, while `EpisodicMemoryStore._write_pg_episode` persists row `"primary"` with `recent_topics_json` / `active_goals_json`. **Fix:** Updated teardown to target `"primary"` and verified clean PostgreSQL state (`PG_COGNITIVE_EPISODES=0`, `PG_WORKING_STATE=0`).
- **Verified Phase C1 Metrics & Regressions:**
  - `tests/test_cognitive_c1.py`: `4/4 passed` (`2.43 s`, exit `0`); `tests/test_visual_phase1.py`: `7/7 passed` (`2.60 s`, exit `0`).
  - Core suites: `test_auto_reply` (`15/15 OK`, exit `0`), `test_intel_dashboard` (`5/5 OK`, exit `0`), `test_leetcode_solver` (`4/4 OK`, exit `0`), `test_name_guard` (`5/5 OK`, exit `0`), `test_whatsapp_fix` (`4/4 OK`, exit `0`), `test_wake_fix` (`10/10 OK`, pre-existing PySide6 `HoloWorldClockWidget` shutdown exit `-1073740940` after `OK`).
  - `ActionRegistry`: `25` active actions (`cognition_control v1.0.0 [normal]` live). `SecurityVault`: `67` files verified (`status: ok`).

### Phase C2 — Ubiquitous Control & IoT Hub
- **What Changed & Why:**
  - Created [`cognitive_engine/iot/__init__.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/iot/__init__.py) and [`cognitive_engine/iot/models.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/iot/models.py) adding isolated `CognitiveBase` PostgreSQL models (`iot_devices`, `iot_command_log`) and `ensure_iot_tables()` without altering `visual_engine` Alembic migrations.
  - Created [`cognitive_engine/iot/adapters.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/iot/adapters.py) implementing strict `ZERO_COST_MODE` + local/LAN validation (`assert_iot_endpoint_allowed`), real [`MqttIoTAdapter`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/iot/adapters.py) (`paho-mqtt 2.1.0` `CallbackAPIVersion.VERSION2`), [`HttpRestIoTAdapter`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/iot/adapters.py) (`httpx`), and [`WakeOnLanAdapter`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/iot/adapters.py) (`102`-byte UDP magic frame). Unreachable brokers/devices fail honestly (`BROKER_OFFLINE` / `DEVICE_UNREACHABLE`) instead of pretending state changes.
  - Created [`cognitive_engine/iot/hub.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/iot/hub.py) (`IoTHubManager`, `get_iot_hub`) managing atomic JSON registry persistence (`memory/iot_devices.json`), PostgreSQL synchronization, telemetry updates, HUD confirmation policy checks (`requires_human_confirmation`), and optional Phase C1 cognition turn logging.
  - Created [`cognitive_engine/iot/router.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/iot/router.py) (`/api/cognitive/iot/status`, `/devices`, `/devices/{device_id}/telemetry`) and mounted it inside [`dashboard/server.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/dashboard/server.py) behind dashboard session auth + Creator biometric checks (`401`/`403`).
  - Created [`actions/iot_hub.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/iot_hub.py) (`TOOL` `v1.0.0`, `security_tier="creator"`) and added `"iot_hub"` to `CREATOR_ONLY_TOOLS` in [`core/security.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/security.py), enforcing 3D Face + Passive Voice Creator access plus [`core/confirm.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/confirm.py) HUD confirmation for locks, power-off/relays, thermostats, and removals.
  - Added local `mosquitto` (`eclipse-mosquitto:2`, `pai_cognitive_mosquitto` bound strictly to `127.0.0.1:1883`) in [`docker-compose.visual.yml`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/docker-compose.visual.yml) + [`mosquitto/mosquitto.conf`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/mosquitto/mosquitto.conf), created [`tests/test_cognitive_c2.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/tests/test_cognitive_c2.py), and re-signed [`PAI/config/biometrics/integrity.sig`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/config/biometrics/integrity.sig) (`68` files, `status: ok`).
- **Problems, Bugs & Fixes:**
  1. *`PerpetualCognitionService.record_turn()` Unexpected `topic` Keyword Argument:* `IoTHubManager.execute_command` initially passed `topic="iot_control"` to `record_turn()`, whereas `record_turn()` accepts `session_id=`. **Fix:** Switched to `session_id="iot_hub"` and isolated unit tests via `sync_cognition=(devices_path is None)`.
  2. *Operator Precedence in `wake_host` Ad-Hoc MAC Detection:* `if dev is None and ":" in device_ref or "-" in device_ref:` evaluated `("-" in device_ref)` even when a registered hyphenated device existed. **Fix:** Grouped parentheses explicitly as `if dev is None and (":" in device_ref or "-" in device_ref):`.
  3. *Docker Mosquitto 2 Loopback Binding:* Mosquitto 2 inside Docker rejects host port-forwarded traffic if configured with internal `listener 1883 127.0.0.1`. **Fix:** Configured container-internal `listener 1883 0.0.0.0` in `mosquitto/mosquitto.conf` while restricting Docker Compose host mapping strictly to `127.0.0.1:1883:1883`.
- **Verified Phase C2 Metrics & Regressions:**
  - Combined `pytest` (`test_cognitive_c1.py` + `test_cognitive_c2.py` + `test_visual_phase1.py`): **`16/16 passed`** (`10.62 s`, exit `0`) including live `pai_cognitive_mosquitto` (`127.0.0.1:1883`) pub/sub, `ThreadingHTTPServer`, UDP WOL packet check, `ZERO_COST_MODE` cloud blocks, `core/confirm.py` gate, PostgreSQL `iot_devices`/`iot_command_log` roundtrip, and `create_iot_router` auth checks (`PG_IOT_DEVICES=0`, `PG_IOT_CMD_LOG=0`).
  - Core suites: `test_auto_reply` (`15/15`, exit `0`), `test_intel_dashboard` (`5/5`, exit `0`), `test_leetcode_solver` (`4/4`, exit `0`), `test_name_guard` (`5/5`, exit `0`), `test_whatsapp_fix` (`4/4`, exit `0`), `test_wake_fix` (`10/10 OK`, pre-existing PySide6 `HoloWorldClockWidget` shutdown exit `-1073740940` after `OK`).
  - `ActionRegistry`: `26` active actions (`iot_hub v1.0.0 [creator]`). `SecurityVault`: `68` files verified (`status: ok`).

### Phase C3 — Advanced Analysis & Tactical Logic
- **What Changed & Why:**
  - Created [`cognitive_engine/tactical/__init__.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/tactical/__init__.py) and [`cognitive_engine/tactical/models.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/tactical/models.py) adding isolated `CognitiveBase` PostgreSQL models (`tactical_telemetry_samples`, `tactical_briefings`) and `ensure_tactical_tables()`.
  - Created [`cognitive_engine/tactical/anomaly.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/tactical/anomaly.py) (`TelemetryAnomalyDetector`, `AnomalyReport`): runs strictly on CPU using `scikit-learn 1.10.0` `IsolationForest`, per-metric standard-deviation attribution drivers, and rolling least-squares trend slopes (`ram_percent`, `vram_used_mb`, `cpu_temp_c`). Reports `INSUFFICIENT_BASELINE` honestly below threshold instead of synthesizing fake scores.
  - Created [`cognitive_engine/tactical/predictor.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/tactical/predictor.py) (`RoutinePredictor`): deterministic time-of-day proximity, weekday/weekend weight, and Markov next-action transition model filtered strictly by Creator biometric privacy tier.
  - Created [`cognitive_engine/tactical/engine.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/tactical/engine.py) (`TacticalEngine`, `get_tactical_engine`) combining CPU ML anomaly alerts, routine forecasts, Phase C1 ongoing goals, and Phase C2 IoT health into prioritized tactical briefings (`NOMINAL` / `ELEVATED_DRIFT` / `ANOMALY`).
  - Created [`actions/tactical_advisor.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/tactical_advisor.py) (`TOOL` `v1.0.0`, `normal` tier for read-only `briefing | anomalies | predict_routine`; Creator biometric verification enforced for `record_sample | learn_routine | reset_baseline`), registered `"tactical_advisor"` in `NORMAL_USER_TOOLS` in [`core/security.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/security.py), and evolved [`core/autonomous_mind.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/autonomous_mind.py), [`actions/proactive.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/proactive.py), and [`main.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/main.py) to pass live `security_mode` context and collect periodic host telemetry inside `_run_system_monitor()`.
  - Created [`tests/test_cognitive_c3.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/tests/test_cognitive_c3.py) and re-signed [`PAI/config/biometrics/integrity.sig`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/config/biometrics/integrity.sig) (`69` files, `status: ok`).
- **Problems, Bugs & Fixes:**
  1. *Creator Routine & Goal Leakage Risk in Shared `autonomous_mind.prompt_context()`:* `PaiLive._build_offline_system_prompt()` calls `autonomous_mind.prompt_context()` globally regardless of active biometric tier. **Fix:** Added optional `security_mode` filtering to `autonomous_mind.prompt_context()` and `autonomous_background_reflection()`, hiding private inner thoughts, Creator goals, and routine predictions in `normal`/`locked` modes while passing live `_security.mode` from `main.py`.
  2. *Test Isolation & Dead Code Hygiene:* Prevented isolated `TacticalEngine` unit tests from touching global Phase C1/C2 files (`isolated_mode`) and removed an unused `StandardScaler` instantiation in `anomaly.py` where zero-variance-guarded manual standardization is used.
  3. *Live `HardwareSnapshot` Attribute Mismatch in `_sample_live_telemetry()`:* Live demonstration caught `_sample_live_telemetry()` calling `snap.get("gpus")` instead of `HardwareSnapshot` attributes (`snap.vram_used_mb`, `snap.gpu_util_pct`), causing live VRAM capture to default to `0.0`. **Fix:** Updated `_sample_live_telemetry()` to read `HardwareSnapshot` attributes directly and added a live-hardware assertion in `tests/test_cognitive_c3.py`.
- **Verified Phase C3 Metrics & Regressions:**
  - Combined `pytest` (`test_cognitive_c1.py` + `test_cognitive_c2.py` + `test_cognitive_c3.py` + `test_visual_phase1.py`): **`20/20 passed`** (`12.24 s`, exit `0`; `PG_TACTICAL_SAMPLES=0`, `PG_TACTICAL_BRIEFINGS=0` post-cleanup).
  - Core suites: `test_auto_reply` (`15/15`, exit `0`), `test_intel_dashboard` (`5/5`, exit `0`), `test_leetcode_solver` (`4/4`, exit `0`), `test_name_guard` (`5/5`, exit `0`), `test_whatsapp_fix` (`4/4`, exit `0`), `test_wake_fix` (`10/10 OK`, pre-existing PySide6 `HoloWorldClockWidget` shutdown exit `-1073740940` after `OK`).
  - `ActionRegistry`: `27` active actions (`tactical_advisor v1.0.0 [normal]`). `SecurityVault`: `69` files verified (`status: ok`).

### Phase C4 — Physical Integration, Robotics Safety & Environmental CV
- **What Changed & Why:**
  - Created [`cognitive_engine/physical/__init__.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/physical/__init__.py) and [`cognitive_engine/physical/models.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/physical/models.py) adding isolated `CognitiveBase` PostgreSQL tables (`physical_scene_observations`, `physical_actuator_events`) and `ensure_physical_tables()`.
  - Created [`cognitive_engine/physical/vision.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/physical/vision.py) (`SpatialAwarenessEngine`) extracting real CPU OpenCV (`cv2`) luminance, edge density, bounding contours, frame-to-frame motion delta (`motion_score` + centroid), annotated visual overlays, optional local [`QwenVLUnderstandProvider`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/providers/vision_qwen.py) (`qwen2.5vl:3b`) semantic scene descriptions, and `GpuExecutionManager`-guarded [`SAM2SegmentationProvider`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/visual_engine/providers/sam2.py) 2D masks without exceeding the single-node `8 GB` VRAM ceiling.
  - Created [`cognitive_engine/physical/actuators.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/physical/actuators.py) (`SafetyClampedActuatorBridge`) reusing Phase C2 `ZERO_COST_MODE` local MQTT/HTTP transports with latched software E-stop, strict joint angle bounds (`JOINT_LIMIT_EXCEEDED`), velocity caps (`max_velocity_pct`, `EXECUTED_CLAMPED`), stale-heartbeat watchdog auto-stop (`WATCHDOG_STALE`), and honest `NO_HARDWARE_CONNECTED` / `ACTUATOR_UNREACHABLE` reporting.
  - Created [`cognitive_engine/physical/engine.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/physical/engine.py) (`PhysicalEngine`, `get_physical_engine`) and [`cognitive_engine/physical/router.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/physical/router.py) (`/api/cognitive/physical/status`, `/actuators`, `/estop`) mounted in [`dashboard/server.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/dashboard/server.py).
  - Created [`actions/physical_control.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/physical_control.py) (`TOOL` `v1.0.0`) and registered `"physical_control"` alongside `"close_camera"` in [`core/security.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/security.py) so `emergency_stop` fires immediately in any biometric mode (`locked`, `normal`, `voice_mismatch`), while actuator registration, motion, homing, and E-stop release remain strictly Creator-gated plus [`core/confirm.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/confirm.py) HUD-confirmed.
  - Created [`tests/test_cognitive_c4.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/tests/test_cognitive_c4.py) and re-signed [`PAI/config/biometrics/integrity.sig`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/config/biometrics/integrity.sig) (`70` files, `status: ok`).
- **Problems, Bugs & Fixes:**
  1. *Safe Pre-Validation Before HUD Confirmation:* Issuing `confirm.request(...)` before checking E-stop state or joint range would prompt the user only to fail after confirmation. **Fix:** Pre-validated E-stop latch, hardware registration, and `joint_limits` inside `actions/physical_control.py` before calling `confirm.request(...)`.
  2. *Universal Emergency Stop Bypass Without Relaxing Actuation Security:* Normal `SecurityManager.is_tool_allowed()` blocks Creator tools before handler dispatch. **Fix:** Routed `physical_control` alongside `close_camera` in `core/security.py` while keeping strict Creator + HUD confirmation enforcement inside `physical_control` for everything except `emergency_stop` and non-locked read-only `status`/`analyze_scene`.
- **Verified Sovereign Mind Final Release Gate (`Phases C1–C4` + Core Preservation):**
  - Combined `pytest` (`test_cognitive_c1..c4.py` + `test_visual_phase1.py`): **`23/23 passed`** (`49.50 s`, exit `0`; OpenCV motion + live Ollama `qwen2.5vl:3b` + live Docker `pai_cognitive_mosquitto` + local HTTP/WOL + `IsolationForest` ML + PostgreSQL roundtrips).
  - Core unit suites: **`43/43 OK`** (`test_auto_reply` `15/15` exit `0`, `test_intel_dashboard` `5/5` exit `0`, `test_leetcode_solver` `4/4` exit `0`, `test_name_guard` `5/5` exit `0`, `test_whatsapp_fix` `4/4` exit `0`, `test_wake_fix` `10/10` exit `0`).
  - `ActionRegistry`: **`28 active`** actions. `SecurityVault`: **`70` signed files**, `status: ok`. All `8` cognitive PostgreSQL tables clean (`0` leftover test rows); `PAI/memory/` untouched by tests.

### Native Holographic Widgets Upgrade (Zero HTML / Zero Localhost UI)
- **What Changed & Why:**
  - Replaced external browser / HTML localhost visual launches with native desktop Stark-style PyQt6 holographic widgets directly inside P.A.I.'s HUD:
    - Upgraded [`core/holo_3d_viewer.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/holo_3d_viewer.py) (`Holo3DCanvas` + `HoloImageStudioWidget`): added pure-Python `.glb`, `.obj`, and `.stl` 3D mesh loader (`load_3d_mesh_arrays`) with component-wise radial explosion, mouse drag + webcam MediaPipe hand-gesture manipulation, removed the `WEB 3D STUDIO` HTML button, and embedded an in-widget Visual Engine mode selector (`SDXL Generate`, `Img2Img Edit`, `BG Remove`, `Upscale 4x`, `Segment SAM2`, `Analyze Qwen-VL`, `2D -> 3D GLB`, `Procedural Tech`).
    - Updated [`actions/holo_studio.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/holo_studio.py) and [`actions/visual_intelligence.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/visual_intelligence.py) to remove `webbrowser.open(...)` HTML/localhost launches and route generated images and `.glb`/`.obj`/`.stl` meshes directly into P.A.I.'s native `HoloImageStudioWidget`.
    - Created [`core/holo_cognitive_widget.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/holo_cognitive_widget.py) (`HoloSovereignWidget`, `code_tag="SOV.05"`, inheriting `HoloFloatWidget`): native PyQt6 holographic deck uniting `COGNITION [C1]`, `IOT HUB [C2]`, `TACTICAL [C3]`, and `PHYSICAL CV [C4]` (including annotated OpenCV/`Qwen2.5-VL` scene preview, `IsolationForest` panel, Creator biometric filtering, `core/confirm.py` confirmation gates, and always-enabled `[EMERGENCY STOP]` button).
    - Wired header toggle pills (`◈ 3D` and `❖ DECK`), `PaiUI.open_sovereign_deck()` / `refresh_sovereign_deck()` / `set_security_manager()` signals in [`ui.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/ui.py) + [`main.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/main.py), and synchronized [`actions/cognition_control.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/cognition_control.py), [`actions/iot_hub.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/iot_hub.py), [`actions/tactical_advisor.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/tactical_advisor.py), and [`actions/physical_control.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/physical_control.py).
    - Added [`tests/test_holo_cognitive_widgets.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/tests/test_holo_cognitive_widgets.py) and re-signed [`PAI/config/biometrics/integrity.sig`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/config/biometrics/integrity.sig) (`71` signed files).
- **Problems, Bugs & Fixes:**
  1. *Multi-Primitive `.glb` Radial Offset Numpy Broadcast Crash (`0xC0000409`):* `self._tri_verts` (`(N, 3, 3)`) + `self._tri_offsets` (`(N, 3)`) triggered a PyQt6 `paintEvent` `ValueError` for `N > 1` multi-component `.glb` meshes. **Fix:** Expanded offsets explicitly as `self._tri_offsets[:, None, :] * sep` in `Holo3DCanvas.paintEvent` and verified real 2-component `.glb`, `.obj`, and binary `.stl` renders cleanly.
  2. *Unshown `MainWindow` Child `isVisible()` Test Failure:* Testing `win._studio_btn.click()` before calling `win.show()` kept child `isVisible() == False` under PyQt6 rules even though the child widget had been opened. **Fix:** Called `win.show()` cleanly inside `test_mainwindow_and_paiui_holo_deck_and_studio_integration`.
  3. *Separate `MainWindow` vs `PaiUI._win` Instance & Lambda Slot Drop in Integration Test:* Creating `MainWindow` separately before passing it to `PaiUI` instantiated two distinct windows. **Fix:** Instantiated `pui = PaiUI(...)` cleanly using `win = pui._win` and switched `_sov_open_sig` to bound slot `_on_sov_open`.
- **Verified Native Holographic Release Gate:**
  - `pytest` (`test_holo_cognitive_widgets.py` + `test_cognitive_c1..c4.py` + `test_visual_phase1.py`): **`28/28 passed`** (`50.10 s`, exit `0`).
  - Core unit suites: `test_auto_reply` (`15/15`, exit `0`), `test_intel_dashboard` (`5/5`, exit `0`), `test_leetcode_solver` (`4/4`, exit `0`), `test_name_guard` (`5/5`, exit `0`), `test_whatsapp_fix` (`4/4`, exit `0`), `test_wake_fix` (`10/10 OK`, pre-existing PySide6 `HoloWorldClockWidget` teardown exit `-1073740940` after `OK`).
  - `ActionRegistry`: **`28 active`** actions. `SecurityVault`: **`71` signed files**, verified `status: ok`.

---

## Pi-Dell 2.2 (Apex Autonomy · Build `d.23.57.v` · Security `sys.knot.5.2/v` · 2027-01-02 19:00)

### Complete Guide, Examples, Live Demo & Visual Preview

Everything runs **natively inside P.A.I.’s PyQt6 Holographic HUD** (`d.23.53.v` header badge, `⚡ OPS` → `OPS.06 // HoloOpsWidget` alongside `◈ 3D` and `❖ DECK`) — **zero HTML or localhost web views added**.

#### Visual Preview — Native PyQt6 Holographic Operations Deck (`OPS.06`)

![P.A.I. Main HUD Showing Build d.23.53.v & OPS.06 Floating Deck](image/demo_pai_mainwindow_ops.png)
*P.A.I. Main HUD showing active build `d.23.53.v`, header controls (`◈ 3D`, `❖ DECK`, `⚡ OPS`), and the live `OPS.06` Operations Deck.*

| `OPS.06 → CALLS` | `OPS.06 → MEMORY` | `OPS.06 → CONTROL` |
| :---: | :---: | :---: |
| ![OPS.06 CALLS Tab — Live ADB + Bluetooth HFP Dialer & Preflight](image/demo_ops_tab_calls.png) | ![OPS.06 MEMORY Tab — Consolidated Cross-Restart Facts & Pinned Entries](image/demo_ops_tab_memory.png) | ![OPS.06 CONTROL Tab — Observe -> Plan -> Act -> Verify Execution Trace](image/demo_ops_tab_control.png) |
| **Live ADB + Bluetooth HFP Dialer & Preflight** | **Consolidated Cross-Restart Facts & Pinned Entries** | **Observe → Plan → Act → Verify Execution Trace** |

| `OPS.06 → SOCIAL` | `OPS.06 → SALES` | `OPS.06 → AUTOPILOT` |
| :---: | :---: | :---: |
| ![OPS.06 SOCIAL Tab — 4-Platform Campaign Queue & Analytics Metrics](image/demo_ops_tab_social.png) | ![OPS.06 SALES Tab — QPainter Revenue Chart & IsolationForest Anomaly Detection](image/demo_ops_tab_sales.png) | ![OPS.06 AUTOPILOT Tab — Room Presence Monitor & Pending Creator Approval Queue](image/demo_ops_tab_autopilot.png) |
| **4-Platform Campaign Queue & Analytics Metrics** | **`QPainter` Revenue Chart & `IsolationForest` Anomaly Detection** | **Room Presence Monitor & Pending Creator Approval Queue** |

#### Detailed Breakdown of All 7 Capabilities + Concrete Examples

1. **Real Phone Calls (`actions/phone_call.py` + `core/telephony/`):**
   - **Architecture:** Zero-cost cellular dialing via Google `adb.exe` (`v37.0.3` at `C:\Users\prosu\AppData\Local\PAI\platform-tools\adb.exe`) + bidirectional audio over Windows Bluetooth Hands-Free (`bthhfenum.sys`). Opens **Turn 1 in English**, listens & detects callee spoken language, adapts subsequent turns in that language via `edge-tts`/SAPI, and enforces `CREATOR_ONLY_TOOLS` + `confirm.py` confirmation custody before dialing.
   - **Verified Live Hardware Preflight:** Reported **`ready: true`** with both Android ADB and Bluetooth HFP endpoints connected cleanly (`missing: []`).
   - **Examples:**
     - *Boss check-in:* `"Hello, boss. Are you busy?"` → Callee replies in Hindi (`"Haan bolo, kya update hai?"`) → PAI switches seamlessly to Hindi (`"Sir, Phase 3 complete ho gaya hai."`).
     - *Mail shortlist alert:* Gmail scan on `careers@nvidia.com` (`Subject: Interview Invitation from Nvidia`) builds: `"Hello, boss. I've checked your mail — Nvidia shortlisted you for their interview for Robotics AI Engineer."`
     - *Third-party relay:* `"Hello Rohit. I'm PAI, Prosun's assistant. He asked me to deliver this message: Please push the robotics CAD repo tonight."`
2. **Hardened Persistent Memory (`core/memory_consolidator.py` + `CognitiveMemoryFact`):**
   - **Architecture:** `MemoryConsolidator` automatically extracts typed facts (`identity`, `preferences`, `projects`, `relationships`, `contacts`, `wishes`, `notes`) in `<2 ms` per user turn across both Gemini Live and offline Ollama, syncs to PostgreSQL table `cognitive_memory_facts`, archives consumed session summaries via `session_archive`, exempts pinned facts from trims, and isolates guest `normal` chats away from Creator memory.
   - **Example:** Utterance `"I prefer Stark cyan HUD themes. I am building dual-GPU local Visual Intelligence. Save contact Rohit +919876543210."` automatically extracts and persists 3 typed facts across cold restarts.
3. **Response Latency Optimization (`core/gemini.py`, `core/ollama_offline.py`, `core/fast_router.py`, `memory/config_manager.py`):**
   - **Measured Before vs After Benchmarks:**
     - `gemini.call` (`FAST`): **`5,266.9 ms` → `356.8 ms` pooled (`93.2%` faster) / `1,258.3 ms` cold (`76.1%` faster)**
     - `fast_route` local deterministic commands (`mute`, `unmute`, `volume`, `open_app`): **`~1,800 ms` LLM round-trip → `80.0 ms` warm (`95.5%` faster)**
     - `OllamaOfflineEngine` (`llama3:latest` CPU RAM): **`10,483.7 ms` cold / `~4,470 ms` warm non-stream → `1,523.7 ms` warm streamed TTFA (`66.0%–85.5%` faster)**
     - Aggressive Gemini Live Tuning enabled: `turn_tuning.enabled=True` (`silence_ms=320`, `end_sensitivity=high`), `proactive_audio=False`, `thinking_enabled=False`, `CHUNK_SIZE=512`, `48 ms` initial playback burst (`~794.4 ms` external Gemini server TTFA floor).
4. **Autonomous Multi-Step Desktop Control (`core/desktop_agent.py` + `actions/computer_control.py`):**
   - **Architecture:** Closed-loop `Observe -> Plan -> Act -> Verify` agent combining Win32 `EnumWindows` (`<15 ms`), depth-3 `pywinauto` UIA control trees, `mss` screen captures, `Gemini FAST` / `Qwen2.5-VL 3B` planning, post-step delta verification, `ESC` abort, and `confirm.py` risk gating (`delete`, `payment`, `submit payment`, `purchase`, `publish`).
   - **Example:** `inspect_ui` returns live foreground HWND controls cleanly, and `run_task` logs verified steps inside `OPS.06 → CONTROL`.
5. **Unified Social Media Manager (`cognitive_engine/social/` + `actions/social_manager.py`):**
   - **Architecture:** Campaign planner, post queue, ComfyUI SDXL artwork linker, and engagement CSV/API analytics across **Instagram, Facebook, LinkedIn, X, YouTube, and Local Studio**, stored in PostgreSQL (`social_campaigns`, `social_posts`, `social_metrics`), requiring `confirm.py` before API publish or opening the authenticated browser composer honestly as `composer_ready`.
   - **Demo Output:** Planned 4 cross-platform posts (`2027-01-02`–`05`); tracked `4,050` impressions, `476` engagements (`11.75% ER`, `5.31% CTR`, `Top: youtube`).
6. **Sales Tracking & Automatic Insights (`cognitive_engine/sales/` + `actions/sales_tracker.py`):**
   - **Architecture:** CSV/XLSX/JSON/Gmail receipt ingestion into `sales_records` + `sales_insights`, `scikit-learn` `IsolationForest` anomaly detection, and native `QPainter` sparkline chart inside `OPS.06 → SALES`.
   - **Demo Output:** 7 ledger deals generated `"Revenue: USD 1,650.00 (6 won / 7 total, Win 85.7%, Growth +217.7%). Top: PAI Enterprise via linkedin. Alerts: 1 anomaly day(s)"`, highlighting `2027-01-06` (`$940.00` vs `$275.00` avg).
7. **Autonomous Workflows While Away (`cognitive_engine/workflows/` + `actions/autonomous_workflows.py`):**
   - **Architecture:** `_run_autonomous_workflows()` monitors Win32 `GetLastInputInfo` + security/camera presence (`PresenceDetector`). Unattended queued tasks execute `Research -> Draft -> Review -> Schedule`, while outbound actions (`phone_call`, `social_manager`, `gmail_reply`) hold safely at `status="awaiting_approval"` for Creator biometric sign-off on return.

#### Architecture Overview (`Pi-Dell 2.2` · Build `d.23.57.v` · Security `sys.knot.5.2/v`)
- **Determinative Build `d.23.57.v` (`23` Major · `57` Minor):** Unifies Gemini Live Audio streaming, offline Ollama streaming (`llama3:latest` / `qwen2.5vl:3b`), dual-GPU Visual Intelligence (`ComfyUI SDXL` / `SAM 2.1` / `Stable Fast 3D`), Sovereign Mind Cognitive Engines (`C1–C4`), and `Pi-Dell 2.2` Operational Automation (`Phases 1–7` + Multi-Transport iPhone/Android Telephony) inside native PyQt6 holographic widgets.
- **Security Architecture `sys.knot.5.2/v`:** `SecurityVault` DPAPI + Fernet encrypted biometric templates, HMAC-SHA256 integrity manifest covering **`80` files (`status: ok`)**, Creator 3D Face + Passive Voice biometric tiers (`CREATOR_ONLY_TOOLS`), `core/confirm.py` interactive draft/execution approval gates, and `ZERO_COST_MODE` enforcement.

### Phase 1 — Latency Optimization Core & Telemetry
- **What Changed & Why:**
  - Eliminated hidden bottlenecks across side-calls, offline Ollama inference, Live audio framing, and repetitive local actions:
    - Added [`core/latency_tracker.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/latency_tracker.py) for rolling thread-safe ms telemetry (`side_call_ms`, `offline_ttfa_ms`, `live_ttfa_ms`, `fast_path_ms`, `discovery_ms`).
    - Added [`core/fast_router.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/fast_router.py) (`<100 ms` local intent router for unambiguous volume/mute/brightness/window/media/studio/open-app commands with `SecurityManager` enforcement).
    - Hardened [`core/gemini.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/gemini.py): added persistent `genai.Client` connection pooling, removed deprecated `404` models (`gemini-2.5-flash-lite`, `gemini-2.0-flash`), promoted healthy REST `gemini-3.1-flash-lite` ahead of Live fallback, and fixed `_live_turn()` to exit immediately on `sc.turn_complete` without the `1.5 s` trailing drain.
    - Updated [`memory/config_manager.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/memory/config_manager.py) & [`core/prompt.txt`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/prompt.txt): enabled Aggressive Live Voice Tuning (`turn_tuning.enabled=True`, `silence_ms=320`, `end_sensitivity="high"`, `proactive_audio=False`, `thinking_enabled=False`) and compacted system instructions while keeping all name-guard/safety clauses intact.
    - Upgraded [`core/ollama_offline.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/ollama_offline.py): added background warmup (`keep_alive="10m"`), `/api/chat` token streaming into progressive sentence/clause SAPI TTS synthesis chunks, and `0.32 s` offline VAD endpointing.
    - Updated [`main.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/main.py) & [`core/action_loader.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/action_loader.py): halved audio `CHUNK_SIZE` (`1024 -> 512`), flushed initial speech onset bursts at `2304` bytes (`~48 ms`) instead of `9600` bytes (`200 ms`), wired `try_fast_route` cleanly, and parallelized AST action pre-verification.
- **Problems, Bugs & Fixes:**
  1. *`test_name_guard` Substring Regression on Compact `prompt.txt`:* Shortening the Prosenjit guard sentence during prompt compression initially threatened `test_name_guard.py:160` (`assertIn("cannot tolerate such behavior", prompt_txt)`). **Fix:** Kept the exact phrase verbatim in `core/prompt.txt` and verified `test_name_guard.py` passes cleanly.
  2. *Ollama `num_ctx` Warmup Mismatch Reloads (`~9.4 s`):* Passing `"num_ctx": 2048` in `_stream_ollama` while `_warmup_model` sent `"prompt": ""` without matching options caused Ollama to reload `llama3:latest` (`4.4 GB`) on Turn 1. **Fix:** Switched `_warmup_model` to `/api/chat` (`num_predict=1`), matched default `num_ctx` options identically, and added first-clause chunk splitting (`_CLAUSE_SPLIT_RE`) so TTS begins speaking before long single-sentence outputs finish.
  3. *Cloud Live External Floor & `pycaw` Cold Import:* `unmute audio` hit a `791 ms` cold `pycaw`/`comtypes` import on first run before settling to `80.0 ms` warm, while cloud Gemini Live carries an external server RTT floor (`~794 ms` TTFA). Both measurements are recorded cleanly.
- **Measured Benchmarks & Verification (`tests/test_latency_v2.py` + regression):**
  - `gemini.call` (`FAST`): **`5266.9 ms` → `1258.3 ms` cold (`76.1%` faster) / `356.8 ms` warm pooled (`93.2%` faster)**
  - `OllamaOfflineEngine` (`llama3:latest`, CPU RAM alongside ComfyUI): **`10483.7 ms` cold / `~4470 ms` warm non-stream → `1523.7 ms` warm streamed TTFA (`66%–85.5%` faster)**
  - `fast_route` local OS command: **`~1800 ms` LLM round-trip → `80.0 ms` warm (`95.5%` faster)**
  - Tests: `tests/test_latency_v2.py`, `tests/test_name_guard.py`, `tests/test_auto_reply.py` → **`25/25 passed`** (`2.40 s`, exit `0`).

### Phase 2 — Hardened Persistent Memory & Auto-Consolidator
- **What Changed & Why:**
  - Upgraded P.A.I. from manual-only `save_memory` calls to continuous cross-restart memory extraction and Postgres persistence across both online and offline modes:
    - Added [`CognitiveMemoryFact`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/cognition/models.py) SQLAlchemy table (`cognitive_memory_facts`) inside [`models.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/cognition/models.py) with pinned-entry protection and confidence/source tracking.
    - Created [`core/memory_consolidator.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/memory_consolidator.py) (`extract_facts_from_text`, `MemoryConsolidator`): runs `<2 ms` deterministic turn extraction (preferences, projects, contacts/phones, identity, relationships, goals), async end-of-session AI extraction (`consolidate_session_ai`), strict privacy separation (`creator` vs `guest_facts.json` in `normal` mode), and pinning/editing helpers.
    - Updated [`memory/memory_manager.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/memory/memory_manager.py): added `"contacts"` category, `pin_memory()`, pinned-item exemption inside `_trim_to_limit()`, and changed `pop_last_session()` to archive popped session summaries into `session_archive` (`get_session_archive`) instead of permanently deleting conversation history.
    - Wired consolidator hooks cleanly into [`cognitive_engine/cognition/cognition_service.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/cognition/cognition_service.py) (with hermetic temp-path isolation for tests), [`core/ollama_offline.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/ollama_offline.py) (`set_cognition_hook` respecting `security_mode`), and [`main.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/main.py) (`_save_session_summary` no longer drops 1–2 turn sessions).
- **Problems, Bugs & Fixes:**
  1. *Silent Regex PatternError Swallowed on Phone Contact Extraction:* Using `r'[\\s\\-()]'` inside `_EXTRACT_RULES` lambda strings compiled `\ - (` as an invalid ASCII character range (`re.PatternError`), causing contact phone numbers to silently fail extraction. **Fix:** Extracted `_clean_phone()` helper cleanly outside regex f-strings.
  2. *Test Pollution & Guest Privilege Leak Guard:* Unisolated `PerpetualCognitionService` or offline hooks could have leaked test strings or normal-user chats into Creator's `long_term.json`. **Fix:** Isolated test temp directories automatically in `PerpetualCognitionService.__init__` and injected `security_mode_fn` via `set_cognition_hook`.
- **Verification (`tests/test_persistent_memory_v2.py` + `C1` + `Phase 1`):**
  - `pytest`: **`13/13 passed`** (`2.73 s`, exit `0`), including live PostgreSQL `cognitive_memory_facts` verification and cold-restart recall checks.

### Phase 3 — Real Phone Calls (Zero-Cost Android ADB + Bluetooth HFP & Multilingual Voice)
- **What Changed & Why:**
  - Enabled genuine zero-cost live voice calls using Creator's paired Android phone/SIM + Bluetooth Hands-Free Profile (`bthhfenum.sys`):
    - Installed official Google Android SDK `platform-tools` (`adb.exe` v37.0.3) locally under `%LOCALAPPDATA%\PAI\platform-tools` and installed free `edge-tts` into `.venv`.
    - Added [`CallTranscriptRecord`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/cognition/models.py) SQLAlchemy table (`call_transcript_records`) inside `CognitiveBase`.
    - Created [`core/telephony/`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/telephony/__init__.py): [`android_hfp_bridge.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/telephony/android_hfp_bridge.py) (hardware preflight, ADB dial/endcall/call-state polling, Windows HFP `sounddevice` bidirectional audio, multilingual `edge-tts`/SAPI speech), [`mail_alert_watcher.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/telephony/mail_alert_watcher.py) (read-only Gmail shortlist/interview parser extracting `company_name` & `job_role`), and [`call_session.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/telephony/call_session.py) (`MultilingualCallEngine`: English Turn 1 opener across `boss_checkin` / `project_update` / `mail_shortlist` / `third_party_relay`, callee language detection, adaptive multi-turn conversation, Postgres + JSON call logging).
    - Added [`actions/phone_call.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/phone_call.py) (`TOOL` v2.0.0) and registered `"phone_call"` inside `CREATOR_ONLY_TOOLS` in [`core/security.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/security.py), enforcing `confirm.py` Creator approval before any cellular dial.
- **Problems, Bugs & Fixes:**
  1. *`SecurityManager.is_tool_allowed()` Keyword Argument `TypeError`:* Calling `is_tool_allowed(tool_name, parameters=...)` in `actions/phone_call.py` and `core/fast_router.py` crashed on `SecurityManager.is_tool_allowed(tool_name)` (1-arg signature previously masked by `MagicMock` in unit test). **Fix:** Updated both call sites to pass 1 positional argument and upgraded `tests/test_latency_v2.py` to verify against real `SecurityManager` instances.
  2. *Interview Role Regex Stopping Early on `"the"`:* `_ROLE_RE` matched `"the"` before `"role of <title>"` when `re.I` was enabled. **Fix:** Rewrote `_ROLE_RE` with explicit `"role|position of"` and `"shortlisted ... for"` alternation groups cleanly extracting multi-word job titles (e.g., `Robotics AI Engineer`).
- **Verification (`tests/test_telephony_v2.py` + Phase 1–2 suites):**
  - `pytest`: **`13/13 passed`** (`4.02 s`, exit `0`), live `ActionRegistry` confirmed **`29 active`** tools (`phone_call` loaded). Preflight honestly reports missing paired Android phone/HFP audio until physical device is paired.

### Phase 4 — Autonomous Multi-Step Desktop Control (`Observe -> Plan -> Act -> Verify`)
- **What Changed & Why:**
  - Replaced blind one-shot clicks/keystrokes with a closed-loop Windows automation agent:
    - Created [`core/desktop_agent.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/desktop_agent.py): fast `<15 ms` Win32 `EnumWindows` discovery, depth-3 `pywinauto` UIA tree control inspection (`Button`, `Edit`, `Document`, `MenuItem`, etc. with exact centers), bounded `Observe -> Plan -> Act -> Verify` loop (`Gemini FAST` with local `Qwen2.5-VL 3B` fallback), UIA text/screen-delta verification after every action, live trace recording, and `ESC`/abort flag support.
    - Upgraded [`actions/computer_control.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/computer_control.py) (`TOOL` v2.0.0) with `inspect_ui`, `run_task`, and `abort_task` actions plus explicit `SecurityManager` Creator-tier checks.
- **Problems, Bugs & Fixes:**
  1. *High-Risk Guard Missed `"Submit Payment"` Form Buttons:* Initial `_HIGH_RISK_RE` only matched `"submit order"` and omitted `"payment"` / `"submit payment"`. **Fix:** Expanded pattern to catch `payment`, `pay now`, `place order`, and `submit (payment|order|form)` cleanly behind `confirm.py`.
- **Verification (`tests/test_desktop_agent_v2.py` + Phases 1–3 suites):**
  - `pytest`: **`17/17 passed`** (`10.09 s`, exit `0`).

### Phase 5 — Unified Social Media Manager
- **What Changed & Why:**
  - Built native multi-platform campaign planning, scheduling, ComfyUI SDXL asset linking, and analytics across Instagram, Facebook, LinkedIn, X, YouTube, and Local Studio:
    - Added [`SocialCampaign`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/social/models.py), `SocialPost`, and `SocialMetricRecord` tables under `CognitiveBase`.
    - Created [`cognitive_engine/social/engine.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/social/engine.py) (`SocialMediaEngine`): AI/template campaign planner, future schedule queue, `VisualOrchestrator` SDXL asset attachment (`ZERO_COST_MODE`), CSV engagement importer (`ER%` / `CTR%`), and confirmation-gated `publish_post()` (`confirm.py` draft review before official API publish or pre-filled Playwright/browser composer fallback without fake "published" claims).
    - Added [`actions/social_manager.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/social_manager.py) (`TOOL` v2.0.0) and added `"social_manager"` to `CREATOR_ONLY_TOOLS`.
- **Problems, Bugs & Fixes:**
  1. *Honest Publishing State When Platform OAuth Tokens Are Absent:* Rather than marking posts `published` without live platform API credentials, unauthenticated channels explicitly open the authenticated browser composer with approved draft copy and mark state as `composer_ready`.
- **Verification (`tests/test_social_v2.py` + Phases 1–4 suites):**
  - `pytest`: **`21/21 passed`** (`10.90 s`, exit `0`), including Postgres campaign/post round-trip and CSV metrics analytics.

### Phase 6 — Sales Tracking & Automatic Insights Engine
- **What Changed & Why:**
  - Built automated pipeline analytics, multi-format ingestion, and ML anomaly detection:
    - Added [`SalesRecord`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/sales/models.py) and `SalesInsight` SQLAlchemy tables under `CognitiveBase`.
    - Created [`cognitive_engine/sales/engine.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/sales/engine.py) (`SalesIntelligenceEngine`, `extract_order_from_email`): ingests CSV/XLSX (`pandas`/`openpyxl`), JSON ledgers, and read-only Gmail payment receipts (`gmail_channel`), calculates net won revenue, AOV, conversion win rate, period growth velocity, top SKU/channel, and `scikit-learn` `IsolationForest` anomaly spikes/drops without fabricating data when empty.
    - Added [`actions/sales_tracker.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/sales_tracker.py) (`TOOL` v2.0.0) and added `"sales_tracker"` to `CREATOR_ONLY_TOOLS`.
- **Verification (`tests/test_sales_v2.py` + Phases 1–5 suites):**
  - `pytest`: **`24/24 passed`** (`11.29 s`, exit `0`), including live Postgres persistence and `IsolationForest` anomaly detection on test sales ledgers.

### Phase 7 — Autonomous Workflows, Native Holographic Operations Deck (`OPS.06`) & Final Release Validation
- **What Changed & Why:**
  - Completed unattended workflow automation and unified all v2.0 operations inside P.A.I.'s native PyQt6 HUD (zero HTML/localhost interfaces):
    - Created [`cognitive_engine/workflows/`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/workflows/__init__.py): [`models.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/workflows/models.py) (`AutonomousWorkflowJob` under `CognitiveBase`), [`presence.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/workflows/presence.py) (`PresenceDetector` combining Win32 `GetLastInputInfo`, security lock, and optional webcam check), and [`engine.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/workflows/engine.py) (`AutonomousWorkflowEngine`: `Research -> Draft -> Review -> Schedule`, strictly holding outbound calls/posts/emails at `awaiting_approval` until Creator biometric return).
    - Added [`actions/autonomous_workflows.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/autonomous_workflows.py) (`TOOL` v2.0.0) and registered `"autonomous_workflows"` inside `CREATOR_ONLY_TOOLS` in [`core/security.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/security.py).
    - Created [`core/holo_ops_widget.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/holo_ops_widget.py) (`HoloOpsWidget`, `code_tag="OPS.06"`): 6-tab Stark holographic deck (`CALLS`, `MEMORY`, `CONTROL`, `SOCIAL`, `SALES` with custom `QPainter` sparkline chart `_SalesSparklineChart`, `AUTOPILOT`) with Creator biometric redaction and live latency badge.
    - Wired `⚡ OPS` header toggle, `_ops_open_sig` / `_ops_refresh_sig`, `PaiUI.open_ops_deck()` / `refresh_ops_deck()`, and background `_run_autonomous_workflows()` loop cleanly in [`ui.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/ui.py) and [`main.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/main.py).
    - Added [`tests/test_workflows_holo_v2.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/tests/test_workflows_holo_v2.py) and re-signed [`PAI/config/biometrics/integrity.sig`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/config/biometrics/integrity.sig) (`80` signed files).
- **Problems, Bugs & Fixes:**
  1. *`HoloFloatWidget` Internal Palette Helper Naming (`_pal` vs `_full_pal`):* `holo_ops_widget.py` initially imported `_pal` instead of `_full_pal` from `core/holo_widgets.py`, raising `ImportError` on test collection. **Fix:** Imported `_full_pal` cleanly matching `HoloSovereignWidget`.
  2. *Social Metrics Right-Edge Label Clipping (`OPS.06 SOCIAL` Tab):* `_soc_perf_lbl` omitted `setWordWrap(True)`, clipping `| Top: youtube` at the right edge of the holographic card. **Fix:** Enabled `setWordWrap(True)` and re-verified clean 2-line wrapping on offscreen render.
  3. *Leftmost Regex Alternation Leaving `"role of "` in Parsed Interview Role:* `_ROLE_RE` matched `shortlisted you for the` before checking `role of`, returning `"role of Robotics AI Engineer"`. **Fix:** Incorporated `(?:(?:role|position)\s+of\s+)?` directly inside the left alternation arm so `"Robotics AI Engineer"` extracts cleanly.
- **Final Verified Release Gate (`Pi-Dell 2.2 · d.23.53.v`):**
  - `v2.0 Phases 1–7` (`test_latency_v2`, `test_persistent_memory_v2`, `test_telephony_v2`, `test_desktop_agent_v2`, `test_social_v2`, `test_sales_v2`, `test_workflows_holo_v2`): **`28/28 passed`** (`11.16 s`, exit `0`; re-verified `test_telephony_v2` `4/4 passed` in `4.04 s` after final regex fix).
  - `Holo Cognitive + Visual + C1–C4` (`test_holo_cognitive_widgets` + `test_cognitive_c1..c4` + `test_social..workflows`): **`32/32 passed`** (`51.83 s`, exit `0`).
  - `Visual Engine Phase 1`: **`7/7 passed`** (`3.55 s`, exit `0`).
  - `Core Regression Suites` (`test_auto_reply`, `test_intel_dashboard`, `test_leetcode_solver`, `test_name_guard`, `test_whatsapp_fix`): **`33/33 passed`** (`11.97 s`, exit `0`).
  - `Post-Spec-Sync HUD & Operations Gate` (`test_workflows_holo_v2`, `test_holo_cognitive_widgets`, `test_auto_reply`, `test_intel_dashboard`): **`28 passed, 1 warning in 8.69s`** (re-verified under `QT_QPA_PLATFORM=offscreen`, exit `0`; prior pre-README run `13.93 s`).
  - `test_wake_fix.py` standalone: **`10/10 OK`** (`6.399 s`).
  - `ActionRegistry`: **`32 active`** actions; `PluginRegistry`: **`3 active`** plugins; `SecurityVault`: **`80` signed files**, verified `status: ok`.

### Pi-Dell 2.2 Specification, Demo Integration & Version Tracking Sync (`2027-01-02 16:53` / `17:12`)
- **What Changed & Why:**
  - Synchronized P.A.I.’s live HUD version badge, window metadata, holographic deck status bar, and README documentation to the Creator’s active release metadata:
    - Updated [`ui.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/ui.py) (`APP_VERSION = "d.23.53.v"`, `APP_PROTOCOL = "sys.knot.5.2/v"`, `APP_CODENAME = "Pi-Dell"`, `APP_UPDATE = "Pi-Dell 2.2"`, `APP_BUILD_TIME = "2027-01-02 16:53"`) and added structured tooltip metadata on the top-left HUD build label + window title.
    - Updated [`core/holo_ops_widget.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/holo_ops_widget.py) status footer (`OPS.06 READY | d.23.53.v | Pi-Dell 2.2 | sys.knot.5.2/v`).
    - Replaced legacy `D.20.1v` / `Pi ∂` / `Sys Knot 4.0.3-v` header badges and updated every stale section across `PAI/README.md`: `# PAI System Specifications Summary` (`d.23.53.v` / `Pi-Dell` / `sys.knot.5.2/v` / `Pi-Dell 2.2` / `2027-01-02 16:53`), `HEADER DECK CONTROLS`, `SECURITY & CORE STATUS`, `Resilient Six-Tier Model Fallback Ladder & Offline Failover`, `Pi-Dell 2.2 Model & Response Latency Benchmark`, `Subsystem Performance Telemetry`, the complete `Project Structure` tree (`32 active` actions, `3 active` plugins, `cognitive_engine/`, `visual_engine/`, `core/`, `tests/`, `config/`), and the unified `Pi-Dell 2.2` changelog.
    - Integrated **all contents** of [`apex_v2_demo_and_preview.md`](file:///C:/Users/prosu/.gemini/antigravity/brain/0fdaaf47-a8bc-4d1d-8ded-20da9e6b803a/apex_v2_demo_and_preview.md) directly into `PAI/README.md` (`Complete Guide, Examples, Live Demo & Visual Preview`, all `7` `OPS.06` preview screenshots copied into `PAI/image/demo_*.png`, concrete capability examples & live demo outputs, `Architecture Overview`, and exact `*Description:*` specification fields) and codified the **`d.<MAJOR>.<MINOR>.v`** update rule (`23` major updates, `53` minor updates logged under `README.md`, `v` version suffix).
- **Problems / Bugs Encountered & How Fixed:**
  1. *Stale Middle-Section Badges, Model-Ladder Count & Incomplete Architecture Tree in `README.md`:* After upgrading the top badges and changelog, the HUD deck diagram, latency benchmark table, telemetry counters, `Nine-Tier Model Fallback Ladder` references (actually 6 tiers in `core/gemini.py` `_LADDERS` plus `LIVE_MODELS` and offline Ollama), and `Project Structure` tree (`25` listed actions vs `32 active` loaded) remained out of sync. **Fix:** Audited all sections against `core/gemini.py` and live startup logs, synchronized every active section and directory entry, and preserved historical changelogs (`Visual Engine`, `Dev Mode v1`, `Sovereign C1–C4`) untouched.
  2. *Non-Portable Carousel Image Paths & Merged `23.53` Version Description:* `apex_v2_demo_and_preview.md` referenced artifact PNGs via `C:/Users/...` paths inside a custom `carousel` fence, and `Main System Version Breakdown` originally lacked separate Major (`23`) vs Minor (`53`) counter semantics. **Fix:** Copied all `7` `demo_*.png` screenshots into `PAI/image/`, embedded them using portable Markdown tables (`image/demo_*.png`), and documented the exact `d.<MAJOR>.<MINOR>.v` tracking protocol so every future major or minor update increments cleanly across `README.md`, `ui.py`, and `core/holo_ops_widget.py`.
  3. *Post-Sync Integrity & HUD Test Re-Verification:* After updating [`ui.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/ui.py), [`core/holo_ops_widget.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/holo_ops_widget.py), and copying preview assets into `PAI/image/`, `SecurityVault` manifest signatures and HUD regression tests needed re-verification. **Fix:** Verified all **`80`** protected files (`VAULT_OK=True`, `status: ok`) and re-verified HUD/Operations regression tests (`28 passed, 1 warning in 8.69s`).

### Minor Update #54 (`d.23.54.v`) — Multi-Transport Zero-Cost Telephony for iPhone & SIM-less Android (`2027-01-02 17:42`)
- **What Changed & Why:**
  - Expanded P.A.I.’s zero-cost live voice calling beyond SIM-required Android ADB (`AndroidHFPTransport`) so both **your primary iPhone (eSIM)** and **SIM-less Android** work seamlessly at `$0` extra API cost:
    - Added [`core/telephony/audio_utils.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/telephony/audio_utils.py): shared `tts_to_pcm16()` (`edge-tts` + `miniaudio` decode + Windows SAPI fallback), pure-NumPy vectorized ITU-T G.711 μ-law (`PCMU`) codec, linear `16 kHz <-> 8 kHz` resampler, reusable `RmsVadCollector`, and local `config/api_keys.json['telephony']` helpers; refactored [`core/telephony/android_hfp_bridge.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/telephony/android_hfp_bridge.py) to reuse shared helpers without duplication.
    - Added [`core/telephony/sip_transport.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/telephony/sip_transport.py) (**`SipVoipTransport`**, `$0` forever): pure-Python RFC 3261 `REGISTER` / `INVITE` / `ACK` / `BYE` + RFC 2617 MD5 Digest auth (`UDP`/`TCP`/`TLS`) + RFC 5389 `STUN` NAT traversal + RFC 3550 `PCMU/8000` RTP audio so P.A.I. calls ring your **iPhone Linphone app natively via Apple CallKit + PushKit** over eSIM 5G/Wi-Fi anywhere.
    - Added [`core/telephony/ws_call_transport.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/telephony/ws_call_transport.py) (**`WebSocketCallTransport`**, `$0` forever) + **`CallRelayHub`** and mounted per-call secret-gated routes (`/call/{call_id}`, `/api/calls/{active,answer,hangup}`, `/ws/call/{call_id}`) in [`dashboard/server.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/dashboard/server.py) + incoming-call tap card in [`dashboard/static/app.html`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/dashboard/static/app.html), plus optional free `ntfy.sh` / Telegram Bot ring notifications.
    - Added [`core/telephony/iphone_phonelink_bridge.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/telephony/iphone_phonelink_bridge.py) (**`IPhonePhoneLinkTransport`**): automates Windows 11 Microsoft Phone Link (`Microsoft.YourPhone`) UIA + paired `iPhone Hands-Free HF Audio` (`bthhfenum.sys`) to place real `+91...` carrier calls over your iPhone eSIM when paired near the PC, with strict honest preflight.
    - Upgraded [`actions/phone_call.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/phone_call.py) (`v2.1.0`: smart `"auto"` transport selection, `configure_transport` with `[SECRET]` password masking, SIP URI + phone `save_contact`), upgraded `OPS.06 → CALLS` in [`core/holo_ops_widget.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/holo_ops_widget.py) (`TRANSPORT` dropdown + native `SETUP` dialog + `d.23.54.v` status bar), updated [`ui.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/ui.py) (`APP_VERSION = "d.23.54.v"`, `APP_BUILD_TIME = "2027-01-02 17:42"`), added [`tests/test_telephony_multi_transport.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/tests/test_telephony_multi_transport.py), and rewrote the **Phone Calling User Manual** (`How to Make Phone Calls with P.A.I. (User Manual)`) in plain end-user language with a 10-second setup picker, screenshot button legend, Troubleshooting FAQ, and [`image/ops_calls_manual.png`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/image/ops_calls_manual.png) in [README.md](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/README.md).
- **Problems / Bugs Encountered & How Fixed:**
  1. *Missing `ffmpeg` Breaking `pydub` Edge-TTS Decode on Windows:* `.venv` had `edge-tts` and `pydub` without `ffmpeg` (`ffmpeg=None`), causing MP3 decode to fail silently into English SAPI fallback. **Fix:** Used `miniaudio.decode(..., SampleFormat.SIGNED16, nchannels=1)` inside `audio_utils.py` for zero-`ffmpeg` native Hindi/Bengali/English PCM synthesis across all transports.
  2. *FastAPI `422 Unprocessable Entity` Under `from __future__ import annotations`:* Importing `Request` and `WebSocket` lazily inside `mount_call_routes()` with postponed annotations caused FastAPI to treat `req: Request` as a required query field (`422`). **Fix:** Moved `FastAPI`/`Request`/`WebSocket` imports to module globals in `ws_call_transport.py`, fixing `200 OK` answers and `401` secret rejection cleanly.
  3. *PostgreSQL Test Failures After Server Restart:* Prior background Docker daemons stopped across server restart (`ensure_*_tables() == False`). **Fix:** Restarted Docker Desktop and `docker compose -f docker-compose.visual.yml up -d` (`pai_visual_postgres`, `pai_visual_redis`, `pai_cognitive_mosquitto`) cleanly.
  4. *`DashboardServer` Port `8000` Collision (`Errno 10048`) When Parallel P.A.I. Instance Held `8000/8001`:* Fixed port binding in [`dashboard/server.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/dashboard/server.py) via `_pick_free_port_pair()` so HTTPS/WSS `DashboardServer` automatically steps to the next clean even port pair (`8002/8003`, etc.) instead of crashing `self._dashboard = None`, keeping `WebSocketCallTransport` active.
- **Verification (`d.23.54.v` · Minor #54 Gate):**
  - `Multi-Transport Telephony & v2.0 + Core Batch 1` (`test_telephony_multi_transport`, `test_telephony_v2`, `test_workflows_holo_v2`, `test_latency_v2`, `test_persistent_memory_v2`, `test_desktop_agent_v2`, `test_social_v2`, `test_sales_v2`, `test_auto_reply`, `test_intel_dashboard`, `test_name_guard`): **`59 passed, 8 warnings in 17.75s`** (exit `0`).
  - `Holo Cognitive + Visual + C1–C4 + Core Batch 2` (`test_holo_cognitive_widgets`, `test_cognitive_c1..c4`, `test_visual_phase1`, `test_leetcode_solver`, `test_whatsapp_fix`): **`36 passed, 2 warnings in 62.54s`** (exit `0`, prior to `dashboard/server.py` port fallback edit).
  - `SecurityVault`: **`80` signed files**, verified `status: ok`.

### Minor Update #55 (`d.23.55.v`) — Synchronous HUD Confirmation Gate Fix (`2027-01-02 18:38`)
- **What Changed & Why:**
  - Fixed a live `TypeError: request_draft() got an unexpected keyword argument 'initial_text'` discovered during the first live phone-call trigger in [`actions/phone_call.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/phone_call.py):
    - Upgraded [`core/confirm.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/confirm.py) (`request()` and `request_draft()`) to cleanly support **both** the legacy async callback contract (used by [`core/auto_reply.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/auto_reply.py), `computer_settings.py`, `dev_mode.py`) **and** synchronous blocking HUD confirmation used by `phone_call.py`, [`cognitive_engine/social/engine.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/social/engine.py), [`cognitive_engine/workflows/engine.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/cognitive_engine/workflows/engine.py), and [`core/desktop_agent.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/desktop_agent.py) (`initial_text=`, `timeout=`, returning `{"approved": bool, "text": str}` or `bool`).
    - Added explicit `channel="phone call"` and `incoming_text` context to [`actions/phone_call.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/phone_call.py) so `DraftConfirmBanner` displays the transport & scenario cleanly while keeping human-only confirmation mandatory.
    - Updated [`ui.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/ui.py) (`APP_VERSION = "d.23.55.v"`, `APP_BUILD_TIME = "2027-01-02 18:38"`) and [`core/holo_ops_widget.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/holo_ops_widget.py) footer, re-signed `SecurityVault`, and added unmocked `core.confirm` integration coverage in [`tests/test_telephony_multi_transport.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/tests/test_telephony_multi_transport.py).
- **Problems / Bugs Encountered & How Fixed:**
  1. *Mocked Confirmation Gates Masked Parameter Signature Mismatch:* Previous `test_telephony_v2`, `test_social_v2`, `test_workflows_holo_v2`, and `test_desktop_agent_v2` tests mocked `core.confirm.request_draft` / `core.confirm.request`, hiding the signature gap until live execution. **Fix:** Added an unmocked end-to-end test in `test_telephony_multi_transport.py` exercising real `confirm.bind` + `confirm.request_draft(initial_text=..., timeout=...)` + `confirm.request(..., timeout=...)` + `confirm.resolve`.
  2. *Non-Hermetic Unit Test Coupled to Live Saved `sip_default_target`:* Once `sip:prosenjitai@sip.linphone.org` → `sip:probanjee@sip.linphone.org` became `SIP=READY` in `api_keys.json`, `test_iphone_phonelink_honest_preflight_and_routing` picked `sip_voip` instead of `api_ws`. **Fix:** Patched `preflight_sip_check` and `load_telephony_config` hermetically inside the test to verify both branches cleanly regardless of host config.
- **Verification (`d.23.55.v` · Minor #55 Gate):**
  - `Multi-Transport Telephony & All Confirm-Gated + Core Suites` (`test_telephony_multi_transport`, `test_telephony_v2`, `test_workflows_holo_v2`, `test_desktop_agent_v2`, `test_social_v2`, `test_sales_v2`, `test_latency_v2`, `test_persistent_memory_v2`, `test_auto_reply`, `test_intel_dashboard`, `test_name_guard`): **`60 passed, 8 warnings in 15.17s`** (exit `0`).
  - Live `sip.linphone.org` `REGISTER` probe (`prosenjitai` → `sip:probanjee@sip.linphone.org`): **`SIP REGISTER OK`** on both `UDP 5060` & `TLS 5061`; `preflight_sip_check()` **`ready: True`**.
  - `SecurityVault`: **`80` signed files**, verified `status: ok`.

### Minor Update #56 (`d.23.56.v`) — Non-Blocking Phone Confirmation & Persistent English Default Language (`2027-01-02 18:50`)
- **What Changed & Why:**
  - Made outbound phone-call confirmation non-blocking in [`actions/phone_call.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/phone_call.py) by passing `run_draft=_execute_confirmed_call` and `on_cancel=_on_cancel_call` into `confirm_gate.request_draft(...)`, so `phone_call` returns `[CONFIRMATION_PENDING]` immediately while preserving `dict` return handling for callers/tests.
  - Set **English** persistently as P.A.I.'s default language across all online, offline, briefing, alert, and session-summary paths:
    - Added `DEFAULT_LANGUAGE = "English"`, `get_default_language()`, and `save_default_language()` in [`memory/config_manager.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/memory/config_manager.py) and persisted `default_language = "English"` in `config/api_keys.json`.
    - Updated `[LANGUAGE]` in [`core/prompt.txt`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/prompt.txt) with `"Default language is English."` so sessions, greetings, briefings, alerts, summaries, and short/noisy audio start and stay in English unless the user intentionally speaks full clear sentences in another language (or on calls after the English opening).
    - Updated [`main.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/main.py) (`_build_offline_system_prompt()`, `_run_briefing()`, `_save_session_summary()`, `_run_background_monitor()`) to use `get_default_language()`.
    - Reset `identity.language` to `"English"`, updated `language_preference_priority`, and converted Spanish `sessions` / `session_archive` summaries in [`memory/long_term.json`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/memory/long_term.json) to English.
    - Updated [`ui.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/ui.py) (`APP_VERSION = "d.23.56.v"`, `APP_BUILD_TIME = "2027-01-02 18:50"`), [`core/holo_ops_widget.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/holo_ops_widget.py) footer, and [`tests/test_latency_v2.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/tests/test_latency_v2.py) (`test_english_default_language_policy`).
- **Problems / Bugs Encountered & How Fixed:**
  1. *Gemini Live Disconnect on 90s Synchronous Call Confirmation:* Blocking inside `_execute_tool()` triggered `Voluntary reconnect requested.` during live calls. **Fix:** Switched `phone_call` to `confirm_gate.request_draft(..., run_draft=_execute_confirmed_call)` so the Live loop returns `[CONFIRMATION_PENDING]` without stalling while the call runs on HUD `CONFIRM`.
  2. *Persistent Startup Spanish Drift:* `memory/long_term.json` held `identity.language = "Spanish"` alongside Spanish session summaries, causing briefings, alerts, and summaries to revert to Spanish on boot. **Fix:** Reset `long_term.json` entries to English and anchored `config_manager.get_default_language()` across `main.py` and `core/prompt.txt`.
  3. *Multi-Suite Qt Process Tear-Down Clash:* Running `test_holo_cognitive_widgets.py` in the same process after three other PyQt6 HUD suites hit an offscreen `paintEvent` access violation (`core/reactor_orb.py:1665`); running cognitive/widget tests in their own clean process isolates Qt GUI state cleanly.
- **Verification (`d.23.56.v` · Minor #56 Gate):**
  - `Core / Telephony / Pi-Dell Suites` (`test_telephony_multi_transport`, `test_telephony_v2`, `test_workflows_holo_v2`, `test_desktop_agent_v2`, `test_social_v2`, `test_sales_v2`, `test_latency_v2`, `test_persistent_memory_v2`, `test_auto_reply`, `test_intel_dashboard`, `test_name_guard`): **`61 passed`**.
  - `Cognitive & Native Holo Widget Suites` (`test_holo_cognitive_widgets`, `test_cognitive_c1`–`test_cognitive_c4`): **`21 passed`**.
  - `SecurityVault`: **`80` signed files**, verified `status: ok`.

### Minor Update #57 (`d.23.57.v`) — SIP URI Validation, RFC 3261 ACK & iPhone HFP Diagnostics (`2027-01-02 19:00`)
- **What Changed & Why:**
  - Repaired the corrupted saved `sip_default_target` (`sip:probanjee@sip.lprobanjee@sip.linphone.orginphone.org` → `sip:probanjee@sip.linphone.org`) that caused live `SIP/2.0 400 Bad Request` rejections on `INVITE`.
  - Hardened [`core/telephony/sip_transport.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/telephony/sip_transport.py):
    - Enforced strict single-`@`, RFC-safe URI validation in `normalize_sip_uri()` and explicit invalid-URI reporting in `preflight_sip_check()`.
    - Fixed RFC 3261 §17.1.1.3 hop-by-hop `ACK` in `SipVoipTransport.wait_for_answer()` (`401`/`407`/`4xx`) to preserve the challenged `INVITE` `Via` `branch` and server `To` header tag, plus clearer actionable messages on `404`/`480`/`503` (reminding the user to verify the Linphone app on iPhone is signed into `sip_default_target`).
  - Hardened [`actions/phone_call.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/actions/phone_call.py) (`configure_transport` validates `sip_default_target` via `normalize_sip_uri` before saving) and [`core/holo_ops_widget.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/holo_ops_widget.py) (`setClearButtonEnabled(True)` on `iPhone Target SIP URI`, `d.23.57.v` status bar).
  - Updated [`core/telephony/iphone_phonelink_bridge.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/telephony/iphone_phonelink_bridge.py) so `preflight_iphone_phonelink_check()` clearly reports when `Phone Link` (`PhoneExperienceHost.exe`) is open on Windows while iPhone Bluetooth Hands-Free (`HFP`) pairing is not completed yet.
  - Updated [`core/telephony/call_session.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/core/telephony/call_session.py) so `MultilingualCallEngine.run_call()` emits dial status immediately (including `WebSocketCallTransport` tap URLs while ringing) instead of waiting until answer/timeout.
  - Added malformed-SIP-URI rejection + isolated `_CALL_LOG_PATH` test coverage in [`tests/test_telephony_multi_transport.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/tests/test_telephony_multi_transport.py) and cleaned synthetic test records from `memory/call_logs.json`.
  - Updated [`ui.py`](file:///c:/Users/prosu/OneDrive/Desktop/projects/project%20perso/P.A.I%20-test%20v/PAI/ui.py) (`APP_VERSION = "d.23.57.v"`, `APP_BUILD_TIME = "2027-01-02 19:00"`).
- **Problems / Bugs Encountered & How Fixed:**
  1. *SIP `400 Bad Request` on `INVITE`:* Pasting `probanjee@sip.linphone.org` into an un-cleared URI field created `sip:probanjee@sip.lprobanjee@sip.linphone.orginphone.org`, which passed `REGISTER` (uses `sip_username`) but failed `INVITE` at `sip.linphone.org`. Live non-ringing `OPTIONS` probe confirmed `SIP REGISTER OK` and round-trip SIP routing over `UDP 5060` when using clean URIs, while revealing `probanjee@sip.linphone.org` returned `503 Service Unavailable` until signed in on the iPhone Linphone app. **Fix:** Reset saved URI, enforced strict URI validation on normalize/save/preflight, added clear-button in UI setup, and surfaced clear `503` sign-in guidance.
  2. *iPhone Phone Link HFP Endpoint Not Active:* `PhoneExperienceHost.exe` was running on Windows, but Windows Bluetooth enumerated only headphones (`PartyPal 50`, `Nirvana Ion ANC`, `OnePlus Nord Buds 2r`, `Rockerz 112`, `Airdopes Prime 701 ANC`) and zero iPhone HFP audio device. **Fix:** Kept honest `UNPAIRED` preflight and clarified exact iPhone Bluetooth QR + Notifications/Calls permission steps (or zero-Bluetooth `api_ws` / `sip_voip` alternatives).
- **Verification (`d.23.57.v` · Minor #57 Gate):**
  - Pending final post-edit verification run (`pytest` + `SecurityVault` + live daemon launch).

---

## 🙏 Third-Party Credits & Lineage

| Asset / Inspiration | Origin | Details |
| --- | --- | --- |
| **Face Geometry** | [MediaPipe](https://github.com/google-ai-edge/mediapipe) | 468-vertex human face model (Apache License 2.0) |
| **UI Sound Effects** | [Pixabay](https://pixabay.com/sound-effects/search/ui%20m%C3%A9dium/) | Reference collection for wake, app-launch, and task UI sound effects: https://pixabay.com/sound-effects/search/ui%20m%C3%A9dium/ |

---

## ⚠️ License

This project is licensed for **personal and non-commercial use only** under the **[Creative Commons Attribution-NonCommercial 4.0 International License (CC BY-NC 4.0)](https://creativecommons.org/licenses/by-nc/4.0/)**.

---

## 👤 Connect with the Creator

Engineered by **Prosun Banerjee** (**probanjee**).

| Platform | Link |
| --- | --- |
| 🌐 **Website** | [probanjee.vercel.app](https://probanjee.vercel.app/) |
| 🐙 **GitHub** | [@probanjee](https://github.com/probanjee) |
| 💡 **LeetCode** | [Prosun01](https://leetcode.com/u/Prosun01) |
| 💼 **LinkedIn** | [Prosun Banerjee](https://linkedin.com/in/prosun-banerjee-545942293) |
| ✉️ **Email** | [prosunbanerjee8@gmail.com](mailto:prosunbanerjee8@gmail.com) |
