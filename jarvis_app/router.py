import os
import random
import re
import threading
import time
import urllib.parse

import pyautogui

from .browser_control import type_text_clipboard
from .logger import get_logger

log = get_logger("jarvis.router")

SHORT_REPLIES_EN = {
    "play": ("Playing now, sir.",),
    "open": ("Opening it now, sir.", "Done, sir."),
    "close": ("Closing it now, sir.", "Done, sir."),
    "search": ("Search opened, sir.",),
    "first": ("Opening the first result, sir.",),
    "done": ("Done, sir.", "At your service, sir."),
    "not_found": ("Not found, sir.",),
    "not_open": ("Not currently open, sir.",),
    "unknown": ("I didn't catch that, sir.",),
}

SHORT_REPLIES_HI = {
    "play": ("Play kar diya sir.", "Chala diya sir."),
    "open": ("Khol diya sir.", "Ho gaya sir."),
    "close": ("Band kar diya sir.", "Ho gaya sir."),
    "search": ("Search khol diya sir.",),
    "first": ("First website khol diya sir.",),
    "done": ("Ho gaya sir.", "Done sir."),
    "not_found": ("Nahi mila sir.",),
    "not_open": ("Khula nahi mila sir.",),
    "unknown": ("Samajh nahi aaya sir.",),
}

YES_WORDS = {"yes", "haan", "ha", "han", "sure", "ok", "okay", "confirm", "pakka", "ji", "yeah", "yep"}
NO_WORDS = {"no", "nahi", "nai", "na", "cancel", "ruk", "nope"}

EXIT_PHRASES = {
    "exit", "quit", "exit jarvis", "quit jarvis", "close jarvis",
    "jarvis exit", "hey jarvis exit", "jarvis quit",
    "jarvis band ho ja", "jarvis band ho jao", "band ho ja", "band ho jao",
    "bye jarvis", "jarvis bye", "goodbye jarvis", "shutdown jarvis",
    "bye", "goodbye", "good bye",
}

LOCK_PHRASES = {
    "lock jarvis", "sleep jarvis", "jarvis lock", "jarvis sleep",
    "so ja", "so ja jarvis", "so jao", "so jao jarvis",
    "lock yourself", "standby", "go to sleep",
}


def _clean_text(text: str) -> str:
    text = (text or "").lower().strip()
    text = re.sub(r"[.,!?।]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _detect_youtube_target(cmd: str):
    if any(p in cmd for p in ("on chrome", "in chrome", "chrome pe", "chrome par", "chrome per", "chrome mein", "chrome me")):
        return "chrome"
    if any(p in cmd for p in ("youtube app", "app mein", "app me", "app pe", "app par", "app per")):
        return "app"
    return None


def _strip_youtube_phrases(text: str) -> str:
    patterns = [
        r"\bon\s+youtube(\s+app)?\b",
        r"\bin\s+youtube(\s+app)?\b",
        r"\byoutube(\s+app)?\s+(pe|par|per|mein|me)\b",
        r"\byoutube\b",
        r"\b(on|in)\s+chrome\b",
        r"\bchrome\s+(pe|par|per|mein|me)\b",
        r"\bchrome\b",
        r"\b(lagao|laga do|chalao|chala do|bajao|baja do|play karo|play|kholo|khol do|open karo|open|dikhao)\b",
        r"\b(please|zara|ek|ko|ka|ki|ke|aur|and|song|video|gaana|music)\b",
    ]
    out = text
    for pat in patterns:
        out = re.sub(pat, " ", out, flags=re.IGNORECASE)
    out = re.sub(r"\s+", " ", out).strip()
    return out or text.strip()


def _strip_web_search_noise(text: str) -> str:
    patterns = [
        r"\b(on|in)\s+(chrome|google|browser|web)\b",
        r"\b(chrome|google|browser)\s+(pe|par|per|mein|me)\b",
        r"\b(first|1st|pehli|pehla|top)\s+(website|site|result|link|page)\b",
        r"\b(par|pe|per|mein|me)\s+(jao|jayo|click|karo|open|kholo|khol\s+do)\b",
        r"\b(aur|and)\s+(open|kholo|khol\s+do|click|go\s+to|visit)\b",
        r"\b(search\s+karo|search\s+karke|search\s+kar\s+do|search\s+for|search|dhundo|open|kholo|khol\s+do|jao|visit|chrome|google|please|zara|ka|ki|ke|ko|aur|and|karo|karke)\b",
    ]
    out = text
    for pat in patterns:
        out = re.sub(pat, " ", out, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", out).strip()


def _extract_after_keywords(cmd: str, keywords):
    for kw in keywords:
        if cmd.startswith(kw + " "):
            return cmd[len(kw):].strip()
    return ""


def _strip_trailing_verbs(text: str, verbs) -> str:
    out = text
    for v in verbs:
        out = re.sub(rf"\b{re.escape(v)}\b$", "", out).strip()
    out = re.sub(
        r"\b(file|folder|app|application|tab|window|page|browser|website|site|wala|wali|ko|bhi|abhi|mera|meri|mere|please|zara|is|iss|isko|ye|yeh)\b",
        " ",
        out,
    )
    return re.sub(r"\s+", " ", out).strip()


def _parse_timer_seconds(cmd: str):
    """Extract duration in seconds from phrases like '5 minutes' or '30 seconds'."""
    m = re.search(r"\b(\d+)\s*(second|seconds|sec|secs|minute|minutes|min|mins|hour|hours|hr|hrs)\b", cmd)
    if not m:
        return None, ""
    val = int(m.group(1))
    unit = m.group(2)
    if unit.startswith("h"):
        return val * 3600, f"{val} hour"
    if unit.startswith("m"):
        return val * 60, f"{val} minute"
    return val, f"{val} second"


class CommandRouter:
    """Hybrid rule-based router supporting British Jarvis & Hinglish responses."""

    def __init__(self, cfg: dict, youtube, pc, speak, on_exit=None, on_lock=None, browser=None, english_mode_fn=None):
        self.cfg = cfg
        self.youtube = youtube
        self.pc = pc
        self.browser = browser
        self.speak = speak
        self.on_exit = on_exit
        self.on_lock = on_lock
        self._english_mode_fn = english_mode_fn
        self.reply_style = str(cfg.get("reply_style", "short")).lower()

        safety = cfg.get("safety", {})
        self.confirm_seconds = float(safety.get("confirm_seconds", 12))
        self.shutdown_delay = int(safety.get("shutdown_delay_seconds", 10))
        self._pending_action = None
        self._pending_expires = 0.0

    def _is_en(self) -> bool:
        if self._english_mode_fn:
            return bool(self._english_mode_fn())
        return str(self.cfg.get("voice", "")).lower().startswith("en-")

    def _say(self, key: str, en_text: str, hi_text: str):
        if self.reply_style == "short":
            bank = SHORT_REPLIES_EN if self._is_en() else SHORT_REPLIES_HI
            if key in bank:
                self.speak(random.choice(bank[key]))
                return
        self.speak(en_text if self._is_en() else hi_text)

    def _say_text(self, en_text: str, hi_text: str):
        self.speak(en_text if self._is_en() else hi_text)

    def has_pending_confirmation(self) -> bool:
        if not self._pending_action:
            return False
        if time.monotonic() > self._pending_expires:
            self._pending_action = None
            return False
        return True

    def _set_pending(self, action_name: str):
        self._pending_action = action_name
        self._pending_expires = time.monotonic() + self.confirm_seconds

    def _handle_pending(self, cmd: str) -> bool:
        words = set(cmd.split())
        action = self._pending_action
        self._pending_action = None

        if "mat karo" in cmd or "rehne do" in cmd or "don't" in cmd or (words & NO_WORDS):
            self._say_text("Cancelled, sir.", "Theek hai sir, cancel kar diya.")
            return True
        if not ("kar do" in cmd or (words & YES_WORDS)):
            self._say_text("Confirmation not received. Action cancelled, sir.", "Confirm nahi hua sir, cancel kar diya.")
            return True

        if action == "shutdown":
            self.pc.schedule_shutdown(restart=False, delay=self.shutdown_delay)
            self._say_text(
                f"Shutting down in {self.shutdown_delay} seconds, sir.",
                f"{self.shutdown_delay} second mein PC shutdown ho raha hai sir.",
            )
        elif action == "restart":
            self.pc.schedule_shutdown(restart=True, delay=self.shutdown_delay)
            self._say_text(
                f"Restarting in {self.shutdown_delay} seconds, sir.",
                f"{self.shutdown_delay} second mein PC restart ho raha hai sir.",
            )
        return True

    def _start_timer(self, seconds: int, label: str):
        def _wait():
            time.sleep(seconds)
            self._say_text(f"Sir, your {label} timer is complete.", f"Sir, aapka {label} timer pura ho gaya.")

        threading.Thread(target=_wait, daemon=True, name="jarvis-timer").start()

    def _gemini_fallback(self, raw_cmd: str):
        ai_cfg = self.cfg.get("ai", {})
        if not ai_cfg.get("enabled", False):
            return False
        api_key = os.environ.get(ai_cfg.get("api_key_env", "GEMINI_API_KEY"), "").strip()
        if not api_key:
            return False
        log.info("Gemini hook ready for future Phase 4: %r", raw_cmd)
        return False

    def execute(self, raw_cmd: str) -> bool:
        cmd = _clean_text(raw_cmd)
        if not cmd:
            return False

        log.info("Command: %s", cmd)
        if self.has_pending_confirmation():
            return self._handle_pending(cmd)

        words = cmd.split()

        # 0. Wake word repeated alone while already listening
        if cmd in ("jarvis", "hey jarvis", "jarvish", "jarves"):
            self._say_text("Yes, sir.", "Ji boliye sir.")
            return True

        # 0b. Lock / sleep Jarvis back to secret phrase standby
        if cmd in LOCK_PHRASES:
            self._say_text("Systems locked, sir.", "Lock kar diya sir.")
            if self.on_lock:
                self.on_lock()
            return True

        # 1. Explicit exit Jarvis (fixed: handles 'jarvis exit', 'exit', 'band ho jao', etc.)
        if cmd in EXIT_PHRASES:
            self._say_text("Good day, sir.", "Ok sir, bye!")
            if self.on_exit:
                self.on_exit()
            return True

        # 1b. Quick help / capabilities
        if any(p in cmd for p in ("what can you do", "kya kar sakte ho", "help me", "commands")):
            self._say_text(
                "I can open and close apps, search Chrome and open the first website, play YouTube, manage tabs, set timers, take screenshots, and control system power, sir.",
                "Main apps aur files open close, Chrome search, first website open, YouTube play, tab control, timer, screenshot aur system control kar sakta hoon sir.",
            )
            return True

        # 2. Power controls (with mandatory voice confirmation!)
        if any(p in cmd for p in ("cancel shutdown", "shutdown cancel", "restart cancel", "cancel restart")):
            self.pc.cancel_shutdown()
            self._say("done", "Cancelled, sir.", "Cancel kar diya sir.")
            return True

        if any(p in cmd for p in ("shutdown pc", "shut down pc", "shutdown the pc", "shut down the pc")) or cmd in ("shutdown", "shut down", "pc band karo"):
            self._set_pending("shutdown")
            self._say_text("Shall I shut down the system, sir? Say yes or no.", "Sir, kya main PC shutdown kar doon? Yes ya No boliye.")
            return True

        if any(p in cmd for p in ("restart pc", "restart the pc", "pc restart")) or cmd == "restart":
            self._set_pending("restart")
            self._say_text("Shall I restart the system, sir? Say yes or no.", "Sir, kya main PC restart kar doon? Yes ya No boliye.")
            return True

        # 2b. Timer ("set timer for 5 minutes", "2 minute ka timer lagao")
        if "timer" in words:
            secs, label = _parse_timer_seconds(cmd)
            if secs and secs > 0:
                self._start_timer(secs, label)
                self._say_text(f"Timer set for {label}, sir.", f"{label} ka timer laga diya sir.")
                return True

        # 2c. Direct typing into active cursor ("type hello world")
        if cmd.startswith("type ") or cmd.startswith("likho "):
            text = raw_cmd.split(" ", 1)[1].strip() if " " in raw_cmd else ""
            if text:
                type_text_clipboard(text)
                self._say("done", "Done, sir.", "Likh diya sir.")
                return True

        # 3. Chrome / browser navigation & tabs (check BEFORE generic media/close!)
        if self.browser:
            # Open #1 result from previous search
            if any(p in cmd for p in (
                "first website", "first site", "first result", "first link",
                "pehli website", "pehla result", "pehla link", "1st website", "1st result",
            )):
                has_search = any(w in words for w in ("search", "dhundo", "find", "karke", "google", "chrome"))
                if not has_search:
                    idx = 0
                    ok, _ = self.browser.open_cached_result(idx)
                    if ok:
                        self._say("first", "Opening the first result, sir.", "First website khol diya sir.")
                    else:
                        self._say("not_found", "No previous search found, sir.", "Pehle koi search nahi mila sir.")
                    return True
                q = _strip_web_search_noise(cmd)
                if q:
                    direct, _, _ = self.browser.search_and_open_first(q)
                    if direct:
                        self._say("first", "Opening the first result, sir.", "First website khol diya sir.")
                    else:
                        self._say("search", "Search opened, sir.", "Search khol diya sir.")
                    return True

            if any(p in cmd for p in ("reopen tab", "restore tab", "pichla tab wapas", "closed tab")):
                self.browser.reopen_tab()
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if any(p in cmd for p in ("new tab", "naya tab", "open tab", "open new tab")):
                self.browser.new_tab()
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if cmd in ("close tab", "close this tab", "ye tab band karo", "tab band karo", "close current tab"):
                self.browser.close_tab()
                self._say("close", "Closing tab, sir.", "Band kar diya sir.")
                return True

            if any(p in cmd for p in ("next tab", "agla tab")):
                self.browser.next_tab()
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if any(p in cmd for p in ("previous tab", "prev tab", "pichla tab")):
                self.browser.prev_tab()
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if any(p in cmd for p in ("refresh", "reload", "page reload")):
                self.browser.refresh()
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if cmd in ("go back", "back", "peeche jao", "piche jao"):
                self.browser.go_back()
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if cmd in ("go forward", "forward", "aage jao"):
                self.browser.go_forward()
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if any(p in cmd for p in ("scroll down", "neeche scroll", "niche scroll", "neeche jao", "niche jao")):
                self.browser.scroll(-600)
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if any(p in cmd for p in ("scroll up", "upar scroll", "upar jao")):
                self.browser.scroll(600)
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if any(p in cmd for p in ("scroll top", "go to top", "top pe jao")):
                self.browser.scroll_top()
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if any(p in cmd for p in ("scroll bottom", "go to bottom", "bottom pe jao")):
                self.browser.scroll_bottom()
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if "zoom in" in cmd:
                self.browser.zoom_in()
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if "zoom out" in cmd:
                self.browser.zoom_out()
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if "reset zoom" in cmd:
                self.browser.zoom_reset()
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if "bookmark" in cmd:
                self.browser.bookmark()
                self._say("done", "Bookmarked, sir.", "Bookmark kar diya sir.")
                return True

            if cmd in ("history", "open history", "chrome history"):
                self.browser.history()
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if cmd in ("open downloads", "chrome downloads", "downloads"):
                self.browser.downloads()
                self._say("done", "Done, sir.", "Ho gaya sir.")
                return True

            if "incognito" in cmd:
                self.browser.open_url("https://www.google.com", incognito=True)
                self._say("open", "Opening incognito window, sir.", "Incognito khol diya sir.")
                return True

        # 3b. Window management commands
        if any(p in cmd for p in ("minimize", "minimise", "chhota karo")):
            self.pc.minimize_active_window()
            self._say("done", "Done, sir.", "Ho gaya sir.")
            return True

        if any(p in cmd for p in ("maximize", "maximise", "bada karo")):
            self.pc.maximize_active_window()
            self._say("done", "Done, sir.", "Ho gaya sir.")
            return True

        if any(p in cmd for p in ("show desktop", "desktop dikhao", "go to desktop")):
            self.pc.show_desktop()
            self._say("done", "Done, sir.", "Ho gaya sir.")
            return True

        if any(p in cmd for p in ("switch window", "next window", "window badlo")):
            self.pc.switch_window()
            self._say("done", "Done, sir.", "Ho gaya sir.")
            return True

        # 3c. Media controls
        if any(p in cmd for p in ("pause", "rok do", "ruk ja", "stop song", "stop the song", "stop music", "stop video", "gaana band", "gaana roko", "music band", "music roko")):
            self.youtube.toggle_play_pause()
            self._say("done", "Paused, sir.", "Ho gaya sir.")
            return True

        file_or_close_intent = any(
            w in words
            for w in ("file", "folder", "explorer", "search", "open", "kholo", "pdf", "doc", "docx", "txt", "close", "band")
        )
        if not file_or_close_intent and any(p in cmd for p in ("play karo", "chalu kar", "resume", "continue")):
            if "youtube" not in cmd and "chrome" not in cmd:
                self.youtube.toggle_play_pause()
                self._say("done", "Done, sir.", "Kar diya sir.")
                return True

        if cmd == "stop":
            self.youtube.toggle_play_pause()
            self._say_text("Paused, sir.", "Pause kar diya sir.")
            return True

        if len(words) <= 5 and any(w in words for w in ("next", "agla")):
            if self.youtube.send_hotkey("shift", "n"):
                self._say("done", "Done, sir.", "Ho gaya sir.")
            else:
                self._say("not_open", "YouTube window not found, sir.", "YouTube window nahi mili sir.")
            return True

        if len(words) <= 4 and any(w in words for w in ("previous", "pichla")):
            if self.youtube.send_hotkey("alt", "left"):
                self._say("done", "Done, sir.", "Ho gaya sir.")
            else:
                self._say("not_open", "YouTube window not found, sir.", "YouTube window nahi mili sir.")
            return True

        if len(words) <= 4 and ("fullscreen" in words or "full screen" in cmd):
            if self.youtube.send_hotkey("f"):
                self._say("done", "Done, sir.", "Ho gaya sir.")
            else:
                self._say("not_open", "YouTube window not found, sir.", "YouTube window nahi mili sir.")
            return True

        # 4. Volume controls
        if "volume" in words and any(w in words for w in ("up", "increase", "badhao", "badha", "zyada", "tej", "louder")):
            self.pc.volume_up()
            self._say_text("Volume increased, sir.", "Volume badha diya sir.")
            return True

        if "volume" in words and any(w in words for w in ("down", "decrease", "kam", "dhima", "slow", "lower")):
            self.pc.volume_down()
            self._say_text("Volume decreased, sir.", "Volume kam kar diya sir.")
            return True

        if len(words) <= 3 and any(w in words for w in ("mute", "unmute")):
            self.pc.volume_mute()
            self._say("done", "Done, sir.", "Ho gaya sir.")
            return True

        # 5. File Explorer Search (explicit)
        if any(p in cmd for p in ("file explorer mein", "file explorer me", "explorer mein", "explorer me", "in file explorer")):
            q = re.sub(
                r"\b(file explorer|explorer|mein|me|in|search|karo|dhundo|find|file|folder|aur|and|open|kholo|khol|do|please|zara|use|usko)\b",
                " ",
                cmd,
            )
            q = re.sub(r"\s+", " ", q).strip()
            if q and self.pc.search_file_explorer(q):
                self._say("search", f"Searching File Explorer for {q}, sir.", f"File Explorer mein {q} search kar diya sir.")
            else:
                self.pc.open_app("explorer")
                self._say("open", "Opening File Explorer, sir.", "File Explorer open kar diya sir.")
            return True

        # 5b. Chrome / Google web search (including "chrome par python search karo")
        if (
            any(p in cmd for p in ("chrome par", "chrome pe", "chrome per", "chrome mein", "chrome me", "on chrome", "google par", "google pe", "google per", "google mein", "google me", "on google"))
            and any(w in words for w in ("search", "dhundo", "find"))
        ):
            q = _strip_web_search_noise(cmd)
            if q:
                if self.browser:
                    self.browser.open_google_search(q)
                else:
                    self.youtube.open_url("https://www.google.com/search?q=" + urllib.parse.quote(q), target="chrome")
                self._say("search", f"Searching Google for {q}, sir.", f"{q} Google par search kar diya sir.")
                return True

        # Trailing search phrase e.g. "resume search karo" / "resume dhundo"
        if re.search(r"\b(search karo|search kar do|dhundo|dhundh do)\b", cmd) and not cmd.startswith("search "):
            q = re.sub(
                r"\b(search karo|search kar do|dhundo|dhundh do|aur|and|open|kholo|khol|do|file|folder|please|zara|google|chrome|pe|par|per|mein|me)\b",
                " ",
                cmd,
            )
            q = re.sub(r"\s+", " ", q).strip()
            if q:
                if "google" in cmd or "chrome" in cmd:
                    if self.browser:
                        self.browser.open_google_search(q)
                    else:
                        self.youtube.open_url("https://www.google.com/search?q=" + urllib.parse.quote(q), target="chrome")
                    self._say("search", "Search opened, sir.", "Search khol diya sir.")
                else:
                    self.pc.search_file_explorer(q)
                    self._say("search", "Search opened, sir.", "Search khol diya sir.")
                return True

        # 6. Close YouTube / App / File window
        if any(p in cmd for p in ("close ", "band karo", "band kar do")):
            if cmd in ("close this", "close window", "close this window", "ye band karo"):
                ok, _ = self.pc.close_active_window()
                if ok:
                    self._say("close", "Closing it now, sir.", "Band kar diya sir.")
                else:
                    self._say("not_open", "No active window to close, sir.", "Khula nahi mila sir.")
                return True

            target_yt = _detect_youtube_target(cmd)
            if "youtube" in cmd:
                ok, where = self.youtube.close(target=target_yt or "auto")
                if ok:
                    label = "YouTube app" if where == "app" else "Chrome YouTube tab"
                    self._say("close", f"{label} closed, sir.", f"{label} band kar diya sir.")
                else:
                    self._say("not_open", "YouTube is not open, sir.", "YouTube open nahi mila sir.")
                return True

            item = _extract_after_keywords(cmd, ("close",))
            if not item:
                item = _strip_trailing_verbs(cmd, ("band karo", "band kar do", "close karo", "close"))
            item = _strip_trailing_verbs(item, ("close",))
            if item:
                ok, matched = self.pc.close_app_or_window(item)
                if ok:
                    self._say("close", f"Closed {matched}, sir.", f"{matched} band kar diya sir.")
                else:
                    self._say("not_open", f"{item} is not open, sir.", f"{item} khula nahi mila sir.")
                return True

        # 7. YouTube playback
        yt_target = _detect_youtube_target(cmd)
        is_yt_play = (
            ("youtube" in cmd and any(w in cmd for w in ("play", "lagao", "laga do", "chalao", "chala do", "bajao", "baja do", "dikhao")))
            or (cmd.startswith("play ") and "play karo" not in cmd)
            or any(p in cmd for p in ("lagao", "laga do", "chalao", "chala do", "bajao", "baja do"))
        )
        if is_yt_play:
            query = cmd
            if any(sep in query for sep in (" aur ", " and ")):
                parts = re.split(r"\b(?:aur|and)\b", query)
                play_parts = [p.strip() for p in parts if any(k in p for k in ("play", "lagao", "chalao", "bajao", "song", "video", "gaana"))]
                if play_parts:
                    query = play_parts[-1]
            if query.startswith("play "):
                query = query[len("play "):].strip()
            query = _strip_youtube_phrases(query)
            if query and query not in ("youtube", "chrome"):
                used, _, direct = self.youtube.play(query, target=yt_target)
                if direct:
                    self._say("play", "Playing now, sir.", "Play kar diya sir.")
                else:
                    self._say("search", "Search opened, sir.", "Search khol diya sir.")
                return True

        # 8. Google search ("search ...")
        if cmd.startswith("search "):
            q = cmd[len("search "):].strip()
            if q:
                if self.browser:
                    self.browser.open_google_search(q)
                else:
                    self.youtube.open_url(
                        "https://www.google.com/search?q=" + urllib.parse.quote(q),
                        target="chrome",
                    )
                self._say("search", "Search opened, sir.", "Search khol diya sir.")
                return True

        # 9. Just open YouTube
        if "youtube" in cmd:
            self.youtube.open_url("https://www.youtube.com", target=yt_target)
            self._say("open", "Opening YouTube, sir.", "YouTube open kar diya sir.")
            return True

        # 10. Open App, Website, or File/Folder
        is_open = (
            cmd.startswith("open ")
            or any(p in cmd for p in ("kholo", "khol do", "open karo"))
        )
        if is_open:
            item = _extract_after_keywords(cmd, ("open",))
            if not item:
                item = _strip_trailing_verbs(cmd, ("kholo", "khol do", "open karo", "open"))
            item = _strip_trailing_verbs(item, ("open",))
            if item:
                # Known website shortcut / domain name (e.g. github, linkedin, chatgpt)
                if self.browser:
                    ok_site, _ = self.browser.open_website_shortcut(item)
                    if ok_site:
                        self._say("open", f"Opening {item}, sir.", f"{item} khol diya sir.")
                        return True

                wants_file = any(w in words for w in ("file", "folder", "pdf", "doc", "docx", "excel", "txt", "resume", "photo", "image"))
                if wants_file:
                    status, name, _ = self.pc.open_file_or_folder(item)
                    if status == "opened":
                        self._say("open", f"Opening {name}, sir.", f"{name} open kar diya sir.")
                        return True
                    self.pc.search_file_explorer(item)
                    self._say("search", "Search opened, sir.", "Search khol diya sir.")
                    return True

                ok, matched = self.pc.open_app(item)
                if ok:
                    self._say("open", f"Opening {matched}, sir.", f"{matched} open kar diya sir.")
                    return True

                status, name, _ = self.pc.open_file_or_folder(item)
                if status == "opened":
                    self._say("open", f"Opening {name}, sir.", f"{name} open kar diya sir.")
                    return True

                self.pc.search_file_explorer(item)
                self._say("search", "Search opened, sir.", "Search khol diya sir.")
                return True

        # 11. Quick system utilities
        if "screenshot" in cmd or "screen shot" in cmd:
            self.pc.take_screenshot()
            self._say_text("Screenshot saved, sir.", "Screenshot save kar diya sir.")
            return True

        if any(p in cmd for p in ("lock screen", "lock pc", "pc lock", "screen lock")):
            self._say_text("Locking screen, sir.", "Screen lock kar raha hoon sir.")
            self.pc.lock_screen()
            return True

        if "battery" in cmd or "charge" in cmd:
            self.speak(self.pc.battery_status())
            return True

        if "time" in words:
            t = time.strftime("%I:%M %p")
            self._say_text(f"It is {t}, sir.", f"Abhi time hai {t} sir.")
            return True

        if "date" in words:
            d = time.strftime("%d %B %Y")
            self._say_text(f"Today is {d}, sir.", f"Aaj ki date hai {d} sir.")
            return True

        # 12. Optional Gemini AI fallback
        if self._gemini_fallback(raw_cmd):
            return True

        self._say("unknown", "I didn't catch that, sir.", "Samajh nahi aaya sir.")
        return False
