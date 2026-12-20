import copy
import json
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE_DIR / "config.json"
CACHE_DIR = BASE_DIR / "cache" / "tts"
LOG_DIR = BASE_DIR / "logs"
DATA_DIR = BASE_DIR / "data"

DEFAULT_CONFIG = {
    "wake_word": "jarvis",
    "wake_aliases": ["jarvis", "jarvish", "jarves", "jarviss", "hey jarvis"],
    "reply_style": "short",
    "security": {
        "require_unlock_phrase": True,
        "unlock_phrases": [
            "hey jarvis it's me",
            "hey jarvis its me",
            "jarvis it's me",
            "jarvis its me",
            "hey jarvis it is me",
            "jarvis it is me",
            "hey jarvis is me",
        ],
        "auto_lock_seconds": 120,
    },
    "voice": "hi-IN-SwaraNeural",
    "english_voice": "en-IN-NeerjaNeural",
    "stt_primary_language": "en-IN",
    "stt_fallback_language": "hi-IN",
    "youtube": {
        "default_target": "app",
        "chrome_profile": "Default",
        "app_id": "agimnkijcaahngcdmfeangaknmldooml",
        "chrome_proxy_path": r"C:\Program Files\Google\Chrome\Application\chrome_proxy.exe",
    },
    "search_folders": [
        r"%USERPROFILE%\Desktop",
        r"%USERPROFILE%\Documents",
        r"%USERPROFILE%\Downloads",
    ],
    "app_aliases": {
        "vscode": "Visual Studio Code",
        "vs code": "Visual Studio Code",
        "vs": "Visual Studio Code",
        "code": "Visual Studio Code",
        "whatsapp": "WhatsApp Web",
        "notepad": "notepad.exe",
        "calculator": "calc.exe",
        "calc": "calc.exe",
        "paint": "mspaint.exe",
        "explorer": "explorer.exe",
        "file explorer": "explorer.exe",
        "files": "explorer.exe",
        "cmd": "cmd.exe",
        "command prompt": "cmd.exe",
        "powershell": "powershell.exe",
        "task manager": "taskmgr.exe",
        "settings": "ms-settings:",
        "chrome": "Google Chrome",
        "youtube": "YouTube",
    },
    "vad": {
        "input_device": "default",
        "sample_rate": 16000,
        "block_ms": 100,
        "min_speech_rms": 50,
        "noise_multiplier": 3.5,
        "silence_seconds": 0.9,
        "max_utterance_seconds": 7.0,
        "min_speech_seconds": 0.35,
    },
    "ai": {
        "enabled": False,
        "provider": "gemini",
        "model": "gemini-2.5-flash",
        "api_key_env": "GEMINI_API_KEY",
    },
    "safety": {
        "confirm_seconds": 12,
        "shutdown_delay_seconds": 10,
    },
}


def ensure_dirs():
    for path in (CACHE_DIR, LOG_DIR, DATA_DIR):
        path.mkdir(parents=True, exist_ok=True)


def _deep_merge(defaults, override):
    result = copy.deepcopy(defaults)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_config():
    ensure_dirs()
    if not CONFIG_PATH.exists():
        save_config(DEFAULT_CONFIG)
        return copy.deepcopy(DEFAULT_CONFIG)
    try:
        with CONFIG_PATH.open("r", encoding="utf-8") as fh:
            user_cfg = json.load(fh)
        if not isinstance(user_cfg, dict):
            return copy.deepcopy(DEFAULT_CONFIG)
        return _deep_merge(DEFAULT_CONFIG, user_cfg)
    except Exception:
        return copy.deepcopy(DEFAULT_CONFIG)


def save_config(cfg):
    ensure_dirs()
    with CONFIG_PATH.open("w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)


def expand_folders(folder_list):
    expanded = []
    for raw in folder_list:
        p = Path(os.path.expandvars(os.path.expanduser(raw)))
        if p.exists() and p.is_dir():
            expanded.append(p)
    return expanded
