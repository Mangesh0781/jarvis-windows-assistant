import collections
import queue
import time

import numpy as np
import requests
import sounddevice as sd
import speech_recognition as sr
from speech_recognition.recognizers import google as google_rec

from .logger import get_logger

log = get_logger("jarvis.listener")


def _rms(block: np.ndarray) -> float:
    if block.size == 0:
        return 0.0
    data = block.astype(np.float32)
    return float(np.sqrt(np.mean(data * data)))


class VoiceListener:
    """Energy-based VAD listener using sounddevice + numpy (lightweight, no PyTorch)."""

    def __init__(self, cfg: dict):
        vad = cfg.get("vad", {})
        self.sample_rate = int(vad.get("sample_rate", 16000))
        self.block_ms = int(vad.get("block_ms", 100))
        self.block_size = max(160, int(self.sample_rate * self.block_ms / 1000))
        self.min_speech_rms = float(vad.get("min_speech_rms", 50))
        self.noise_multiplier = float(vad.get("noise_multiplier", 3.0))
        self.max_threshold = float(vad.get("max_threshold", 220))
        self.silence_seconds = float(vad.get("silence_seconds", 0.9))
        self.max_utterance_seconds = float(vad.get("max_utterance_seconds", 7.0))
        self.min_speech_seconds = float(vad.get("min_speech_seconds", 0.30))
        self.input_device = self._resolve_input_device(vad.get("input_device", "default"))

        self.primary_lang = cfg.get("stt_primary_language", "en-IN")
        self.fallback_lang = cfg.get("stt_fallback_language", "hi-IN")
        self.threshold = self.min_speech_rms
        self._http = requests.Session()
        self.last_rms = 0.0

    def _resolve_input_device(self, spec):
        if spec in (None, "", "default"):
            return None
        if isinstance(spec, int):
            return spec
        target = str(spec).lower().strip()
        try:
            for idx, dev in enumerate(sd.query_devices()):
                if dev.get("max_input_channels", 0) > 0 and target in dev.get("name", "").lower():
                    return idx
        except Exception:
            pass
        return None

    def active_mic_name(self) -> str:
        try:
            dev_idx = self.input_device if self.input_device is not None else sd.default.device[0]
            return sd.query_devices(dev_idx)["name"]
        except Exception:
            return "default"

    def set_input_device(self, device_index):
        self.input_device = device_index
        self.calibrate()

    def calibrate(self, duration: float = 1.0):
        """Measure room noise floor via 25th-percentile RMS (ignores driver spikes & brief chatter)."""
        try:
            frames = int(self.sample_rate * duration)
            rec = sd.rec(
                frames,
                samplerate=self.sample_rate,
                channels=1,
                dtype="int16",
                device=self.input_device,
            )
            sd.wait()
            # Discard first 300ms (driver/Bluetooth wake-up spike)
            skip = int(self.sample_rate * 0.3)
            trimmed = rec[skip:] if len(rec) > skip else rec
            blk = max(160, int(self.sample_rate * 0.1))
            usable = (len(trimmed) // blk) * blk
            if usable >= blk:
                blocks = trimmed[:usable].reshape(-1, blk)
                ambient = float(np.percentile([_rms(b) for b in blocks], 25))
            else:
                ambient = _rms(trimmed)
            raw_thresh = max(self.min_speech_rms, ambient * self.noise_multiplier)
            self.threshold = min(self.max_threshold, raw_thresh)
            log.info(
                "Mic calibrated [%s]: ambient_p25=%.1f, threshold=%.1f",
                self.active_mic_name(),
                ambient,
                self.threshold,
            )
        except Exception as exc:
            log.warning("Mic calibration failed, using default threshold %.1f: %s", self.threshold, exc)
            if self.input_device is not None:
                self.input_device = None

    def _record_utterance(
        self,
        stop_check=None,
        wait_timeout: float = 0.0,
        on_speech_start=None,
    ):
        """
        Wait for speech energy above threshold, record until silence or max duration.
        Returns raw int16 numpy array or None if stopped/timed out.
        """
        audio_q: queue.Queue = queue.Queue()
        pre_roll_blocks = max(3, int(0.5 / (self.block_ms / 1000.0)))
        pre_roll = collections.deque(maxlen=pre_roll_blocks)
        silence_limit = max(2, int(self.silence_seconds / (self.block_ms / 1000.0)))
        max_blocks = max(10, int(self.max_utterance_seconds / (self.block_ms / 1000.0)))
        min_blocks = max(2, int(self.min_speech_seconds / (self.block_ms / 1000.0)))

        def callback(indata, frames, time_info, status):
            if status:
                log.debug("Audio status: %s", status)
            audio_q.put(indata.copy())

        started = False
        collected = []
        silent_blocks = 0
        active_blocks = 0
        max_block_rms = 0.0
        start_wait = time.monotonic()

        try:
            with sd.InputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="int16",
                blocksize=self.block_size,
                device=self.input_device,
                callback=callback,
            ):
                while True:
                    if stop_check and stop_check():
                        return None
                    if not started and wait_timeout > 0 and (time.monotonic() - start_wait) >= wait_timeout:
                        return None

                    try:
                        block = audio_q.get(timeout=0.2)
                    except queue.Empty:
                        continue

                    rms = _rms(block)
                    self.last_rms = rms

                    if not started:
                        pre_roll.append(block)
                        if rms >= self.threshold:
                            started = True
                            collected.extend(pre_roll)
                            collected.append(block)
                            silent_blocks = 0
                            active_blocks = 1
                            max_block_rms = rms
                            if on_speech_start:
                                on_speech_start()
                    else:
                        collected.append(block)
                        if rms > max_block_rms:
                            max_block_rms = rms
                        if rms < (self.threshold * 0.85):
                            silent_blocks += 1
                        else:
                            silent_blocks = 0
                            active_blocks += 1

                        if silent_blocks >= silence_limit or len(collected) >= max_blocks:
                            break
        except Exception as exc:
            log.error("Audio stream error: %s", exc)
            time.sleep(0.5)
            return None

        if active_blocks < min_blocks:
            return None
        audio = np.concatenate(collected, axis=0)
        log.info(
            "Speech captured: %.2fs (active=%d, threshold=%.0f, max_rms=%.0f)",
            len(audio) / self.sample_rate,
            active_blocks,
            self.threshold,
            max_block_rms,
        )
        return audio

    def _transcribe_l16(self, pcm_bytes: bytes, lang: str) -> str:
        """Send raw PCM16 directly to Google STT (bypasses flac-win32.exe completely)."""
        rb = google_rec.create_request_builder(
            endpoint=google_rec.ENDPOINT,
            key=None,
            language=lang,
            filter_level=0,
        )
        resp = self._http.post(
            rb.build_url(),
            data=pcm_bytes,
            headers={"Content-Type": f"audio/l16; rate={self.sample_rate}"},
            timeout=10,
        )
        if resp.status_code != 200:
            raise sr.RequestError(f"HTTP {resp.status_code}")
        parser = google_rec.OutputParser(show_all=False, with_confidence=False)
        return parser.parse(resp.text)

    def _transcribe(self, audio_array: np.ndarray, allow_fallback: bool = True) -> str:
        pcm_bytes = audio_array.tobytes()
        for idx, lang in enumerate((self.primary_lang, self.fallback_lang)):
            if idx == 1 and (not allow_fallback or not lang or lang == self.primary_lang):
                break
            try:
                text = self._transcribe_l16(pcm_bytes, lang)
                cleaned = (text or "").strip().lower()
                if cleaned:
                    log.debug("STT (%s): %s", lang, cleaned)
                    return cleaned
            except sr.UnknownValueError:
                log.info("STT (%s): could not understand audio", lang)
                continue
            except (sr.RequestError, requests.RequestException) as exc:
                log.warning("STT request error (%s): %s", lang, exc)
                break
            except Exception as exc:
                log.warning("STT unexpected error (%s): %s", lang, exc)
                break
        return ""

    def listen_utterance(
        self,
        stop_check=None,
        wait_timeout: float = 0.0,
        on_speech_start=None,
        allow_fallback: bool = True,
    ) -> str:
        audio = self._record_utterance(
            stop_check=stop_check,
            wait_timeout=wait_timeout,
            on_speech_start=on_speech_start,
        )
        if audio is None:
            return ""
        return self._transcribe(audio, allow_fallback=allow_fallback)
