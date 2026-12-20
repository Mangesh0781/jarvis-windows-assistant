import asyncio
import ctypes
import hashlib
import os
import threading
import time
import uuid
from pathlib import Path

import edge_tts
import pyttsx3

from .config import CACHE_DIR, ensure_dirs
from .logger import get_logger

log = get_logger("jarvis.voice")

VOICE_PRESETS = {
    "JARVIS British (Oliver)": ("en-GB-OliverNeural", "+2%", "-4Hz"),
    "Indian Male (Prabhat)": ("en-IN-PrabhatNeural", "+4%", "-2Hz"),
    "Hindi Male (Madhur)": ("hi-IN-MadhurNeural", "+5%", "-2Hz"),
    "Hindi Female (Swara)": ("hi-IN-SwaraNeural", "+0%", "+0Hz"),
}

ENGLISH_COMMON_PHRASES = (
    "Standby mode active, sir.",
    "Welcome back, sir.",
    "At your service, sir.",
    "Yes, sir.",
    "Systems locked, sir.",
    "Done, sir.",
    "Playing now, sir.",
    "Opening it now, sir.",
    "Closing it now, sir.",
    "Opening the first result, sir.",
    "Search opened, sir.",
    "Cancelled, sir.",
    "Not found, sir.",
    "Not currently open, sir.",
    "I didn't catch that, sir.",
    "Volume increased, sir.",
    "Volume decreased, sir.",
    "Paused, sir.",
    "Screenshot saved, sir.",
    "Good day, sir.",
    "Please say your unlock phrase, sir.",
    "Access denied, sir. Systems locked.",
    "Jarvis online, sir.",
)

HINGLISH_COMMON_PHRASES = (
    "Jarvis standby par hai sir.",
    "Welcome back sir, boliye.",
    "Lock kar diya sir.",
    "Ji sir.",
    "Ji boliye sir.",
    "Ho gaya sir.",
    "Done sir.",
    "Kar diya sir.",
    "Play kar diya sir.",
    "Chala diya sir.",
    "Khol diya sir.",
    "Band kar diya sir.",
    "Search khol diya sir.",
    "Cancel kar diya sir.",
    "Nahi mila sir.",
    "Khula nahi mila sir.",
    "Samajh nahi aaya sir.",
    "Volume badha diya sir.",
    "Volume kam kar diya sir.",
    "Ok sir, bye!",
    "Unlock phrase boliye sir.",
    "Locked hai sir.",
)


def is_english_voice(voice_name: str) -> bool:
    return str(voice_name or "").lower().startswith("en-")


def _play_mp3_mci(mp3_path: Path):
    """Play an MP3 natively via Windows winmm.dll (no PowerShell, zero extra deps)."""
    winmm = ctypes.windll.winmm
    alias = f"jarvis_{uuid.uuid4().hex[:8]}"
    buf = ctypes.create_unicode_buffer(512)
    path_str = str(mp3_path.resolve())

    def mci(cmd: str) -> int:
        return winmm.mciSendStringW(cmd, buf, len(buf), None)

    opened = False
    try:
        rc = mci(f'open "{path_str}" type mpegvideo alias {alias}')
        if rc != 0:
            raise RuntimeError(f"MCI open failed (code {rc})")
        opened = True
        rc = mci(f"play {alias} wait")
        if rc != 0:
            raise RuntimeError(f"MCI play failed (code {rc})")
    finally:
        if opened:
            mci(f"stop {alias}")
            mci(f"close {alias}")


class VoiceEngine:
    def __init__(self, cfg: dict, on_speak=None):
        ensure_dirs()
        self.cfg = cfg
        self.voice = cfg.get("voice", "en-GB-OliverNeural")
        self.english_voice = cfg.get("english_voice", self.voice)
        self.rate = cfg.get("voice_rate", "+2%")
        self.pitch = cfg.get("voice_pitch", "-4Hz")
        self.muted = False
        self.is_speaking = False
        self.on_speak = on_speak
        self._lock = threading.Lock()
        self._synth_lock = threading.Lock()
        self._winmm_available = os.name == "nt"

    def prefers_english_replies(self) -> bool:
        mode = str(self.cfg.get("language_mode", "auto")).lower()
        if mode == "english":
            return True
        if mode == "hinglish":
            return False
        return is_english_voice(self.voice)

    def set_voice(self, voice_name: str, rate: str = "+0%", pitch: str = "+0Hz"):
        self.voice = voice_name
        self.english_voice = voice_name
        self.rate = rate
        self.pitch = pitch
        self.prewarm_async()

    def _cache_path(self, text: str, voice_name: str, rate: str, pitch: str) -> Path:
        key = hashlib.sha256(
            f"{voice_name}|{rate}|{pitch}|{text.strip()}".encode("utf-8")
        ).hexdigest()[:24]
        return CACHE_DIR / f"{key}.mp3"

    async def _synthesize_async(self, text: str, voice_name: str, rate: str, pitch: str, target: Path):
        tmp_path = target.with_name(f"{target.stem}_{uuid.uuid4().hex[:6]}.tmp")
        try:
            communicate = edge_tts.Communicate(text, voice_name, rate=rate, pitch=pitch)
            await communicate.save(str(tmp_path))
            if tmp_path.exists() and tmp_path.stat().st_size > 0:
                tmp_path.replace(target)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink(missing_ok=True)
                except Exception:
                    pass

    def _ensure_audio_file(self, text: str, voice_name: str, rate: str = None, pitch: str = None) -> Path:
        r = self.rate if rate is None else rate
        p = self.pitch if pitch is None else pitch
        target = self._cache_path(text, voice_name, r, p)
        if target.exists() and target.stat().st_size > 0:
            return target
        with self._synth_lock:
            if target.exists() and target.stat().st_size > 0:
                return target
            asyncio.run(self._synthesize_async(text, voice_name, r, p, target))
        return target

    def _speak_pyttsx3(self, text: str):
        try:
            engine = pyttsx3.init()
            engine.setProperty("rate", 172)
            engine.say(text)
            engine.runAndWait()
            engine.stop()
        except Exception as exc:
            log.error("pyttsx3 fallback failed: %s", exc)

    def prewarm_async(self):
        phrases = ENGLISH_COMMON_PHRASES if self.prefers_english_replies() else HINGLISH_COMMON_PHRASES
        voice_name, rate, pitch = self.voice, self.rate, self.pitch

        def _worker():
            for phrase in phrases:
                try:
                    self._ensure_audio_file(phrase, voice_name, rate, pitch)
                except Exception as exc:
                    log.debug("Prewarm skipped for %r: %s", phrase, exc)
                    continue

        threading.Thread(target=_worker, daemon=True, name="tts-prewarm").start()

    def speak(self, text: str, use_english: bool = False):
        text = (text or "").strip()
        if not text:
            return
        log.info("JARVIS: %s", text)
        if self.on_speak:
            try:
                self.on_speak(text)
            except Exception:
                pass
        if self.muted:
            return

        voice_name = self.english_voice if use_english else self.voice
        with self._lock:
            self.is_speaking = True
            try:
                mp3 = self._ensure_audio_file(text, voice_name)
                if self._winmm_available and mp3.exists() and mp3.stat().st_size > 0:
                    _play_mp3_mci(mp3)
                    return
                raise RuntimeError("MP3 missing or non-Windows playback")
            except Exception as exc:
                log.warning("Edge-TTS/MCI failed (%s), falling back to pyttsx3", exc)
                self._speak_pyttsx3(text)
            finally:
                time.sleep(0.15)
                self.is_speaking = False
