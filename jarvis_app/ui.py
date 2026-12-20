import math
import os
import re
import threading
import time
import tkinter as tk

from .browser_control import BrowserController
from .config import CONFIG_PATH, LOG_DIR, load_config, save_config
from .listener import VoiceListener
from .logger import get_logger
from .pc_control import PCController
from .router import CommandRouter
from .startup import disable_autostart, enable_autostart, is_autostart_enabled
from .voice import VOICE_PRESETS, VoiceEngine
from .youtube import YouTubeController

log = get_logger("jarvis.ui")


def _normalize(text: str) -> str:
    text = (text or "").lower().strip()
    text = text.replace("’", "'")
    text = re.sub(r"[.,!?।]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _extract_after_wake(heard: str, wake_aliases):
    low = _normalize(heard)
    for alias in wake_aliases:
        alias_low = _normalize(alias)
        if alias_low in low:
            return True, low.split(alias_low, 1)[1].strip(" ,.!?")
    return False, ""


def _match_unlock_phrase(heard: str, unlock_phrases):
    low = _normalize(heard)
    low_no_apos = low.replace("'", "")
    for phrase in unlock_phrases:
        p = _normalize(phrase)
        p_no_apos = p.replace("'", "")
        if p in low:
            return True, low.split(p, 1)[1].strip(" ,.!?")
        if p_no_apos in low_no_apos:
            idx = low_no_apos.find(p_no_apos)
            after = low_no_apos[idx + len(p_no_apos):].strip(" ,.!?")
            return True, after
    return False, ""


STATE_THEMES = {
    "Locked":      ("#6366f1", "#312e81", "#0f1024", "#c7d2fe", 1.2),
    "Checking":    ("#818cf8", "#4338ca", "#16183b", "#e0e7ff", 4.5),
    "Ready":       ("#00e5ff", "#0e7490", "#061523", "#a5f3fc", 2.0),
    "Hearing":     ("#38bdf8", "#0284c7", "#08233d", "#e0f2fe", 5.5),
    "Listening":   ("#22d3ee", "#0891b2", "#072638", "#cffafe", 6.5),
    "Working":     ("#22c55e", "#15803d", "#062113", "#bbf7d0", 8.0),
    "Speaking":    ("#f59e0b", "#b45309", "#241606", "#fef3c7", 4.2),
    "Confirm":     ("#eab308", "#a16207", "#261f05", "#fef08a", 5.0),
    "Paused":      ("#f97316", "#9a3412", "#261207", "#fed7aa", 0.4),
}


class JarvisOrb:
    def __init__(self):
        self.cfg = load_config()
        self.wake_aliases = self.cfg.get("wake_aliases", [self.cfg.get("wake_word", "jarvis")])
        self.show_hud_toast = bool(self.cfg.get("show_hud_toast", True))

        sec = self.cfg.get("security", {})
        self.require_unlock = bool(sec.get("require_unlock_phrase", True))
        self.unlock_phrases = sec.get(
            "unlock_phrases",
            ["hey jarvis it's me", "hey jarvis its me", "jarvis it's me", "jarvis its me"],
        )
        self.auto_lock_seconds = float(sec.get("auto_lock_seconds", 120))
        self.unlocked = not self.require_unlock
        self._unlocked_until = 0.0

        self._state_name = "Locked" if self.require_unlock else "Ready"
        self._status_label = "STANDBY" if self.require_unlock else "READY"
        self._angle = 0.0
        self._pulse_phase = 0.0
        self._toast_after_id = None

        self.voice = VoiceEngine(self.cfg, on_speak=self._on_jarvis_speak)
        self.listener = VoiceListener(self.cfg)
        self.youtube = YouTubeController(self.cfg)
        self.browser = BrowserController(self.cfg)
        self.pc = PCController(self.cfg)
        self.router = CommandRouter(
            self.cfg,
            youtube=self.youtube,
            pc=self.pc,
            browser=self.browser,
            speak=self.voice.speak,
            on_exit=self.close_app,
            on_lock=self._lock_now,
            english_mode_fn=self.voice.prefers_english_replies,
        )

        self.running = True
        self.paused = False
        self._manual_listen_event = threading.Event()
        self._cmd_lock = threading.Lock()

        self._build_ui()
        self._animate()
        self.worker_thread = threading.Thread(target=self._voice_loop, daemon=True, name="voice-loop")
        self.worker_thread.start()

    def _build_ui(self):
        self.root = tk.Tk()
        self.root.title("J.A.R.V.I.S")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.95)

        self.size = 142
        c = self.size // 2
        self._cx, self._cy = c, c

        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        x_pos = screen_w - self.size - 28
        y_pos = screen_h - self.size - 72
        self.root.geometry(f"{self.size}x{self.size}+{x_pos}+{y_pos}")

        bg_key = "#010101"
        self.root.configure(bg=bg_key)
        self.root.wm_attributes("-transparentcolor", bg_key)

        self.canvas = tk.Canvas(
            self.root, width=self.size, height=self.size, bg=bg_key, highlightthickness=0, bd=0
        )
        self.canvas.pack(fill="both", expand=True)

        # Arc Reactor layered elements
        self.glow_ring = self.canvas.create_oval(6, 6, self.size - 6, self.size - 6, outline="#312e81", width=2)
        self.outer_arcs = []
        for i in range(6):
            arc = self.canvas.create_arc(
                10, 10, self.size - 10, self.size - 10,
                start=i * 60, extent=34, style="arc", outline="#6366f1", width=3,
            )
            self.outer_arcs.append(arc)

        self.mid_ring = self.canvas.create_oval(
            20, 20, self.size - 20, self.size - 20, outline="#312e81", width=1, fill="#0f1024"
        )

        self.inner_arcs = []
        for i in range(3):
            arc = self.canvas.create_arc(
                25, 25, self.size - 25, self.size - 25,
                start=i * 120, extent=72, style="arc", outline="#6366f1", width=2,
            )
            self.inner_arcs.append(arc)

        # Tick marks around the reactor bezel
        self.ticks = []
        for i in range(12):
            ang = math.radians(i * 30)
            r1 = c - 17
            r2 = c - 12
            x1, y1 = c + r1 * math.cos(ang), c + r1 * math.sin(ang)
            x2, y2 = c + r2 * math.cos(ang), c + r2 * math.sin(ang)
            self.ticks.append(self.canvas.create_line(x1, y1, x2, y2, fill="#312e81", width=1))

        # Core plasma ring (pulses with voice / RMS)
        self.core_ring = self.canvas.create_oval(34, 34, self.size - 34, self.size - 34, outline="#6366f1", width=2, fill="#0f1024")
        self.title_id = self.canvas.create_text(
            c, c - 8, text="J.A.R.V.I.S", fill="#f0f9ff", font=("Segoe UI", 9, "bold")
        )
        self.status_id = self.canvas.create_text(
            c, c + 10, text="STANDBY", fill="#c7d2fe", font=("Segoe UI", 7, "bold")
        )
        self.dot_id = self.canvas.create_oval(c - 3, c + 20, c + 3, c + 26, fill="#6366f1", outline="")

        # Floating transcript HUD toast (shown only when speaking / hearing)
        self._toast = tk.Toplevel(self.root)
        self._toast.overrideredirect(True)
        self._toast.attributes("-topmost", True)
        self._toast.attributes("-alpha", 0.92)
        self._toast.configure(bg="#061523", highlightbackground="#00e5ff", highlightthickness=1)
        self._toast_label = tk.Label(
            self._toast, text="", bg="#061523", fg="#e0f7ff",
            font=("Segoe UI", 9), justify="left", wraplength=245, padx=10, pady=6,
        )
        self._toast_label.pack()
        self._toast.withdraw()

        self._drag_x = 0
        self._drag_y = 0
        self._dragged = False
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", self._show_menu)

        self._menu = tk.Menu(self.root, tearoff=0)
        self.root.protocol("WM_DELETE_WINDOW", self.close_app)

    def _show_toast(self, text: str, accent: str = "#00e5ff", duration_ms: int = 3400):
        if not self.show_hud_toast or not self.running:
            return

        def _update():
            if not self.running:
                return
            try:
                self._toast_label.config(text=text[:140])
                self._toast.config(highlightbackground=accent)
                self._toast.update_idletasks()
                tw = self._toast.winfo_reqwidth()
                th = self._toast.winfo_reqheight()
                ox = self.root.winfo_x()
                oy = self.root.winfo_y()
                tx = max(12, ox - tw - 10)
                ty = max(12, oy + (self.size - th) // 2)
                self._toast.geometry(f"+{tx}+{ty}")
                self._toast.deiconify()
                if self._toast_after_id:
                    self.root.after_cancel(self._toast_after_id)
                self._toast_after_id = self.root.after(duration_ms, self._toast.withdraw)
            except tk.TclError:
                pass

        self.root.after(0, _update)

    def _on_jarvis_speak(self, text: str):
        self._show_toast(f"JARVIS: {text}", accent="#f59e0b", duration_ms=3200)

    def _animate(self):
        if not self.running:
            return
        try:
            key = self._state_name
            if self.voice.is_speaking and key not in ("Locked", "Paused"):
                key = "Speaking"
            primary, dim, fill, text_col, speed = STATE_THEMES.get(key, STATE_THEMES["Ready"])

            self._angle = (self._angle + speed) % 360
            self._pulse_phase = (self._pulse_phase + 0.16) % (2 * math.pi)

            # Audio-reactive radius boost
            rms_norm = min(1.0, self.listener.last_rms / 1200.0) if key in ("Hearing", "Listening", "Checking") else 0.0
            if self.voice.is_speaking:
                rms_norm = 0.55 + 0.45 * abs(math.sin(self._pulse_phase * 2.3))
            pulse = 2.0 * math.sin(self._pulse_phase) + 5.0 * rms_norm

            # Rotate outer & inner reactor arcs
            for i, arc in enumerate(self.outer_arcs):
                self.canvas.itemconfig(arc, start=(i * 60 + self._angle) % 360, outline=primary)
            for i, arc in enumerate(self.inner_arcs):
                self.canvas.itemconfig(arc, start=(i * 120 - self._angle * 1.45) % 360, outline=primary)

            self.canvas.itemconfig(self.glow_ring, outline=dim)
            self.canvas.itemconfig(self.mid_ring, outline=dim, fill=fill)
            for t in self.ticks:
                self.canvas.itemconfig(t, fill=dim)

            pad = max(26, 34 - pulse)
            self.canvas.coords(self.core_ring, pad, pad, self.size - pad, self.size - pad)
            self.canvas.itemconfig(self.core_ring, outline=primary, fill=fill)
            self.canvas.itemconfig(self.status_id, text=self._status_label, fill=text_col)
            self.canvas.itemconfig(self.dot_id, fill=primary)
        except tk.TclError:
            return
        self.root.after(55, self._animate)

    def set_state(self, state_name: str, status_label: str = None):
        self._state_name = state_name
        self._status_label = (status_label or state_name).upper()

    def _unlock_session(self):
        self.unlocked = True
        self._unlocked_until = time.monotonic() + self.auto_lock_seconds
        log.info("Jarvis unlocked for %ds", int(self.auto_lock_seconds))

    def _refresh_unlock_timer(self):
        if self.require_unlock and self.unlocked:
            self._unlocked_until = time.monotonic() + self.auto_lock_seconds

    def _lock_now(self):
        if self.require_unlock:
            self.unlocked = False
            self._unlocked_until = 0.0
            log.info("Jarvis locked")
            self.set_state("Locked", "STANDBY")

    def _check_auto_lock(self):
        if self.require_unlock and self.unlocked and time.monotonic() > self._unlocked_until:
            self._lock_now()

    def _on_press(self, event):
        self._drag_x = event.x
        self._drag_y = event.y
        self._dragged = False

    def _on_drag(self, event):
        if abs(event.x - self._drag_x) > 3 or abs(event.y - self._drag_y) > 3:
            self._dragged = True
        new_x = self.root.winfo_x() + (event.x - self._drag_x)
        new_y = self.root.winfo_y() + (event.y - self._drag_y)
        self.root.geometry(f"+{new_x}+{new_y}")

    def _on_release(self, event):
        if not self._dragged:
            self._manual_listen_event.set()

    def _say_localized(self, en_text: str, hi_text: str):
        self.voice.speak(en_text if self.voice.prefers_english_replies() else hi_text)

    def _show_menu(self, event):
        self._menu.delete(0, tk.END)
        self._menu.add_command(label="Listen Now", command=lambda: self._manual_listen_event.set())
        if self.require_unlock:
            self._menu.add_command(
                label="Lock Jarvis" if self.unlocked else "Unlock Jarvis",
                command=self._lock_now if self.unlocked else self._unlock_session,
            )
        self._menu.add_command(
            label="Resume Mic" if self.paused else "Pause Mic",
            command=self._toggle_pause,
        )
        self._menu.add_command(
            label="Unmute Voice" if self.voice.muted else "Mute Voice",
            command=self._toggle_mute,
        )
        self._menu.add_command(
            label=f"HUD Transcript: {'ON' if self.show_hud_toast else 'OFF'}",
            command=self._toggle_toast,
        )

        # Voice preset switcher
        voice_menu = tk.Menu(self._menu, tearoff=0)
        for label, (vname, vrate, vpitch) in VOICE_PRESETS.items():
            mark = "* " if vname == self.voice.voice else ""
            voice_menu.add_command(
                label=f"{mark}{label}",
                command=lambda n=vname, r=vrate, p=vpitch: self._select_voice(n, r, p),
            )
        self._menu.add_cascade(label="Select Voice", menu=voice_menu)

        yt_label = (
            "YouTube Default: App (Switch to Chrome)"
            if self.youtube.default_target == "app"
            else "YouTube Default: Chrome (Switch to App)"
        )
        self._menu.add_command(label=yt_label, command=self._toggle_youtube_default)

        mic_menu = tk.Menu(self._menu, tearoff=0)
        try:
            import sounddevice as sd
            seen = set()
            for idx, dev in enumerate(sd.query_devices()):
                if dev.get("max_input_channels", 0) > 0 and dev.get("hostapi") == 0:
                    name = dev["name"]
                    if name in seen or "sound mapper" in name.lower():
                        continue
                    seen.add(name)
                    mark = "* " if name == self.listener.active_mic_name() else ""
                    mic_menu.add_command(
                        label=f"{mark}{name}",
                        command=lambda i=idx, n=name: self._select_mic(i, n),
                    )
        except Exception:
            mic_menu.add_command(label="Default Mic", state="disabled")
        self._menu.add_cascade(label="Select Microphone", menu=mic_menu)

        autostart_on = is_autostart_enabled()
        self._menu.add_command(
            label=f"Auto-Start on Boot: {'ON' if autostart_on else 'OFF'}",
            command=self._toggle_autostart,
        )
        self._menu.add_command(
            label="Recalibrate Mic",
            command=lambda: threading.Thread(target=self.listener.calibrate, daemon=True).start(),
        )
        self._menu.add_separator()
        self._menu.add_command(label="Open Config", command=lambda: os.startfile(str(CONFIG_PATH)))
        self._menu.add_command(label="Open Logs", command=lambda: os.startfile(str(LOG_DIR)))
        self._menu.add_separator()
        self._menu.add_command(label="Exit Jarvis", command=self.close_app)
        try:
            self._menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._menu.grab_release()

    def _toggle_pause(self):
        self.paused = not self.paused
        if self.paused:
            self.set_state("Paused", "PAUSED")
        else:
            self.set_state("Locked" if not self.unlocked else "Ready", "STANDBY" if not self.unlocked else "READY")

    def _toggle_mute(self):
        self.voice.muted = not self.voice.muted
        log.info("Voice muted: %s", self.voice.muted)

    def _toggle_toast(self):
        self.show_hud_toast = not self.show_hud_toast
        self.cfg["show_hud_toast"] = self.show_hud_toast
        save_config(self.cfg)

    def _select_voice(self, voice_name: str, rate: str, pitch: str):
        self.cfg["voice"] = voice_name
        self.cfg["english_voice"] = voice_name
        self.cfg["voice_rate"] = rate
        self.cfg["voice_pitch"] = pitch
        save_config(self.cfg)
        self.voice.set_voice(voice_name, rate, pitch)
        threading.Thread(
            target=lambda: self._say_localized("At your service, sir.", "Ji sir, main ready hoon."),
            daemon=True,
        ).start()
        log.info("Switched voice to: %s (%s, %s)", voice_name, rate, pitch)

    def _toggle_youtube_default(self):
        new_target = "chrome" if self.youtube.default_target == "app" else "app"
        self.youtube.default_target = new_target
        self.cfg.setdefault("youtube", {})["default_target"] = new_target
        save_config(self.cfg)
        log.info("YouTube default switched to: %s", new_target)

    def _select_mic(self, device_index: int, name: str):
        self.cfg.setdefault("vad", {})["input_device"] = name
        save_config(self.cfg)
        threading.Thread(target=self.listener.set_input_device, args=(device_index,), daemon=True).start()
        log.info("Switched microphone to: %s", name)

    def _toggle_autostart(self):
        if is_autostart_enabled():
            disable_autostart()
        else:
            enable_autostart()

    def close_app(self):
        self.running = False
        self._manual_listen_event.set()
        try:
            self.root.after(0, self.root.destroy)
        except Exception:
            pass

    def _run_command(self, cmd: str):
        with self._cmd_lock:
            self._refresh_unlock_timer()
            self.set_state("Working", "WORKING")
            self._show_toast(f"YOU: {cmd}", accent="#22c55e", duration_ms=2600)
            self.router.execute(cmd)

    def _voice_loop(self):
        self.listener.calibrate()
        threading.Thread(target=self.pc.refresh_shortcuts, daemon=True, name="app-index").start()
        self.voice.prewarm_async()

        if self.require_unlock:
            self.set_state("Locked", "STANDBY")
            self._say_localized("Standby mode active, sir.", "Jarvis standby par hai sir.")
        else:
            self.set_state("Ready", "READY")
            self._say_localized("Jarvis online, sir.", "Jarvis ready hai sir.")

        while self.running:
            self._check_auto_lock()

            if self.paused and not self._manual_listen_event.is_set():
                self.set_state("Paused", "PAUSED")
                self._manual_listen_event.wait(timeout=0.3)
                continue

            if self._manual_listen_event.is_set():
                self._manual_listen_event.clear()
                self.set_state("Listening", "LISTENING")
                if self.require_unlock and not self.unlocked:
                    self._say_localized("Please say your unlock phrase, sir.", "Unlock phrase boliye sir.")
                else:
                    self._say_localized("Yes, sir.", "Ji boliye sir.")
                heard = self.listener.listen_utterance(
                    stop_check=lambda: not self.running,
                    wait_timeout=6.0,
                )
                if not heard:
                    continue
                if self.require_unlock and not self.unlocked:
                    ok, after = _match_unlock_phrase(heard, self.unlock_phrases)
                    if ok:
                        self._unlock_session()
                        if after:
                            self._run_command(after)
                        else:
                            self._say_localized("Welcome back, sir.", "Welcome back sir, boliye.")
                    else:
                        log.info("Ignored while locked: %s", heard)
                        self._say_localized("Access denied, sir. Systems locked.", "Locked hai sir.")
                else:
                    self._run_command(heard)
                continue

            if self.router.has_pending_confirmation():
                self.set_state("Confirm", "CONFIRM?")
                reply = self.listener.listen_utterance(
                    stop_check=lambda: not self.running,
                    wait_timeout=self.router.confirm_seconds,
                )
                if reply:
                    self._run_command(reply)
                continue

            if self.require_unlock and not self.unlocked:
                self.set_state("Locked", "STANDBY")
                heard = self.listener.listen_utterance(
                    stop_check=lambda: not self.running or self.paused or self._manual_listen_event.is_set(),
                    wait_timeout=0.0,
                    on_speech_start=lambda: self.set_state("Checking", "VERIFY"),
                )
                if not self.running or not heard:
                    continue
                log.info("Locked heard: %s", heard)
                ok, after = _match_unlock_phrase(heard, self.unlock_phrases)
                if not ok:
                    continue
                self._unlock_session()
                if after:
                    self._run_command(after)
                else:
                    self.set_state("Ready", "READY")
                    self._say_localized("Welcome back, sir.", "Welcome back sir, boliye.")
                continue

            self.set_state("Ready", "READY")
            heard = self.listener.listen_utterance(
                stop_check=lambda: not self.running or self.paused or self._manual_listen_event.is_set(),
                wait_timeout=2.0,
                on_speech_start=lambda: self.set_state("Hearing", "HEARING"),
            )
            if not self.running or not heard:
                continue

            log.info("Heard: %s", heard)
            ok_unlock, after_unlock = _match_unlock_phrase(heard, self.unlock_phrases)
            if ok_unlock:
                self._refresh_unlock_timer()
                if after_unlock:
                    self._run_command(after_unlock)
                else:
                    self._say_localized("Yes, sir.", "Ji boliye sir.")
                continue

            matched, after_wake = _extract_after_wake(heard, self.wake_aliases)
            if not matched:
                continue

            if after_wake:
                self._run_command(after_wake)
            else:
                self.set_state("Listening", "LISTENING")
                self._say_localized("Yes, sir.", "Ji sir.")
                cmd = self.listener.listen_utterance(
                    stop_check=lambda: not self.running,
                    wait_timeout=6.0,
                )
                if cmd:
                    self._run_command(cmd)

    def run(self):
        log.info("Jarvis v3 started (voice=%s, require_unlock=%s)", self.voice.voice, self.require_unlock)
        self.root.mainloop()
        log.info("Jarvis v3 stopped")
