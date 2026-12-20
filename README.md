# J.A.R.V.I.S — Lightweight Windows Voice Assistant

A sleek, ultra-lightweight desktop voice assistant built in **Python** for Windows — engineered to run smoothly even on modest hardware (**Intel i5 M 520 / 6 GB RAM**) with an animated **Arc Reactor HUD Orb**, British neural voice, Hinglish + English command support, and zero heavy ML models.

## Highlights

- **Animated Arc Reactor HUD Orb** — Pure `tkinter` floating always-on-top orb with counter-rotating concentric arcs, audio-reactive plasma core, drag-to-move, click-to-talk, and an auto-hiding live transcript toast.
- **Iron Man-Style Neural Voice** — Defaults to `en-GB-OliverNeural` (tuned rate & pitch) with native Windows `winmm.dll` MCI playback and SHA-256 disk caching (~0.5 ms cache hits, no PowerShell spawn lag). Switch live between British Male (`Oliver`), Indian Male (`Prabhat`), Hindi Male (`Madhur`), and Hindi Female (`Swara`) from the right-click menu.
- **FLAC-Free Energy VAD Listener** — Custom `sounddevice` + `numpy` Voice Activity Detection with `p25` noise-floor calibration, pre-roll buffer, 1-click mic switcher, and direct `audio/l16` PCM streaming to Google STT (`en-IN` + `hi-IN` fallback). Bypasses `flac-win32.exe` crashes completely.
- **Security Standby Mode** — Boots locked (`STANDBY`) and ignores casual speech until the configurable unlock phrase (`"Hey Jarvis, it's me"`) is spoken. Auto-locks after inactivity, plus mandatory voice confirmation for `shutdown` / `restart`.
- **Smart Browser & YouTube Automation**:
  - Search Google/Chrome and **open the #1 organic website directly** (`"chrome par python tutorial search karo aur first website par jao"`).
  - Direct YouTube playback to your **installed YouTube App (Chrome PWA)** or a **Chrome tab** (`"hanuman chalisa lagao youtube par"` / `"chrome pe ..."`).
  - Tab controls (`new tab`, `close tab`, `reopen tab`, `next/previous tab`, `refresh`, `back/forward`, `scroll`, `zoom`, `bookmark`, `downloads`, `history`, `incognito`).
- **Windows PC Control** — Start Menu app indexing & launching, safe soft-close (`WM_CLOSE` preserves unsaved work prompts), scoped file search + File Explorer (`search-ms:`) fallback, window management (`minimize`, `maximize`, `show desktop`, `switch window`), clipboard typing, timers, volume/mute, screenshot, lock screen, battery status, and silent Windows Auto-Start (`pythonw.exe`).

## Architecture

```mermaid
flowchart LR
    Mic["Mic (sounddevice + VAD)"] --> STT["Direct L16 Google STT"]
    STT --> Gate["Unlock & Safety Gate"]
    Gate --> Router["Hybrid Command Router (EN + Hinglish)"]
    Router --> YT["YouTube PWA / Chrome"]
    Router --> Web["Browser & Search Automation"]
    Router --> PC["Windows PC & Window Control"]
    Router --> Voice["Cached Edge-TTS + winmm.dll MCI"]
    Voice --> UI["Arc Reactor HUD Orb + Toast"]
```

## Project Structure

```text
Jarvis/
├── jarvis.py                 # Single-instance launcher
├── config.json               # Voice, VAD, YouTube, security & aliases config
├── start_jarvis.bat          # Portable Windows launcher
├── requirements.txt
└── jarvis_app/
    ├── config.py             # Config loader & defaults
    ├── logger.py             # Rotating file logger (logs/jarvis.log)
    ├── voice.py              # Cached Edge-TTS + native MCI playback + presets
    ├── listener.py           # Energy VAD + p25 calibration + FLAC-free STT
    ├── youtube.py            # YouTube PWA / Chrome controller
    ├── browser_control.py    # Web search + open #1 result + Chrome shortcuts
    ├── pc_control.py         # App index, WM_CLOSE, file search, system controls
    ├── router.py             # English + Hinglish command router & timers
    ├── startup.py            # Silent Windows Startup shortcut & mutex
    └── ui.py                 # Animated Arc Reactor Orb, HUD toast & menu
```

## Quick Start

```bash
pip install -r requirements.txt
python jarvis.py
```

Or double-click `start_jarvis.bat`.

> **Note:** On first launch, copy or customize `config.json` (your personal `config.json`, `logs/`, and `cache/` are ignored by `.gitignore`). Right-click the Arc Reactor orb to switch **Voice**, **Microphone**, **YouTube Default (App/Chrome)**, **HUD Transcript**, or **Auto-Start on Boot**.

## Sample Voice Commands

| Category | Example Commands (English / Hinglish) |
|---|---|
| **Unlock / Lock** | `"Hey Jarvis, it's me"` / `"lock jarvis"` / `"exit jarvis"` |
| **Web & Chrome** | `"chrome par python tutorial search karo aur first website par jao"` · `"open first website"` · `"open github"` · `"new tab"` · `"close tab"` · `"scroll down"` · `"reopen tab"` · `"incognito"` |
| **YouTube** | `"hanuman chalisa lagao youtube par"` · `"chrome pe arijit singh play karo"` · `"pause"` / `"resume"` · `"next"` · `"fullscreen"` · `"youtube band karo"` |
| **Apps & Files** | `"open notepad"` · `"vs code band karo"` · `"resume file kholo"` · `"file explorer mein resume search karo"` |
| **PC & Utilities** | `"minimize"` / `"maximize"` / `"show desktop"` · `"set timer for 5 minutes"` · `"volume up"` / `"mute"` · `"screenshot"` · `"battery"` · `"time"` · `"shutdown pc"` (voice confirmed) |

## Future Roadmap

- Optional **Gemini API** fallback for open-ended conversational AI (hook ready in `router.py`).
- On-device **speaker verification** (voiceprint unlock) & offline wake word.
- Exact percentage volume (`pycaw`) & custom multi-step routines (*"coding mode"*).

## License

MIT License — feel free to fork, customize, and build your own assistant.
